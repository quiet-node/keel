"""Tests for skills/ticket/check_ticket.py: the ticket body check."""

import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "shared"))
sys.path.insert(0, str(HERE.parent / "skills" / "ticket"))

import check_ticket  # noqa: E402
import ticket_sections  # noqa: E402

TYPES = ["feature", "bug", "docs", "tidy-up", "rules", "test", "perf"]
CONFIG = {
    "project": {"owners": ["quiet-node"]},
    "tickets": {"types": {name: "x" for name in TYPES}},
}
CONFIG_PATH = "/proj/.claude/keel.toml"


def make_body(ticket_type="feature", drop=(), blank=(), heading="##", newline="\n"):
    """Build a complete ticket body of ticket_type, minus the dropped or blanked sections."""
    parts = []
    for name in ticket_sections.required_sections(ticket_type, CONFIG):
        if name in drop:
            continue
        text = ticket_type if name == "Type" else "text"
        if name in blank:
            text = ""
        parts.append(f"{heading} {name}{newline}{text}{newline}")
    return newline.join(parts)


def run_all(*argv, config=CONFIG):
    """Run main in process with load_file patched; return (exit code, stdout, stderr, load mock)."""
    out, err = io.StringIO(), io.StringIO()
    with (
        mock.patch.object(check_ticket.keel_config, "load_file", return_value=config) as load,
        contextlib.redirect_stdout(out),
        contextlib.redirect_stderr(err),
    ):
        code = check_ticket.main(list(argv))
    return code, out.getvalue(), err.getvalue(), load


def run_main(*argv, config=CONFIG):
    """Like run_all, without stderr: (exit code, stdout, load mock)."""
    code, out, _, load = run_all(*argv, config=config)
    return code, out, load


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
    def check(self, body, config=CONFIG):
        path = self.write("body.md", body)
        return run_main("--body-file", path, "--config", CONFIG_PATH, config=config)

    def test_missing_section_reported(self):
        code, out, _ = self.check(make_body("feature", drop=("Out of scope",)))
        self.assertEqual((code, out), (1, "missing: Out of scope\n"))

    def test_complete_body_passes(self):
        code, out, _ = self.check(make_body("feature"))
        self.assertEqual((code, out), (0, ""))

    def test_one_line_per_missing_section(self):
        code, out, _ = self.check(make_body("bug", drop=("Why", "Actual")))
        self.assertEqual((code, out), (1, "missing: Why\nmissing: Actual\n"))

    def test_both_heading_levels(self):
        for heading in ("##", "###"):
            with self.subTest(heading=heading):
                self.assertEqual(self.check(make_body(heading=heading))[0], 0)

    def test_heading_case_is_ignored(self):
        body = make_body("rules").replace("## Goal", "## GOAL").replace("## Why", "## why")
        self.assertEqual(self.check(body)[0], 0)

    def test_crlf_body_passes(self):
        self.assertEqual(self.check(make_body("test", newline="\r\n"))[0], 0)

    def test_empty_and_no_response_are_missing(self):
        for label, text in [("empty", ""), ("spaces", "  \n \t"), ("placeholder", "_No response_")]:
            with self.subTest(text=label):
                body = make_body("feature").replace("## Goal\ntext", f"## Goal\n{text}")
                code, out, _ = self.check(body)
                self.assertEqual((code, out), (1, "missing: Goal\n"))

    def test_missing_type_is_reported_as_missing(self):
        code, out, _ = self.check(make_body("feature", drop=("Type",)))
        self.assertEqual((code, out), (1, "missing: Type\n"))

    def test_extra_sections_follow_type(self):
        for ticket_type in TYPES:
            for extra in ticket_sections.required_sections(ticket_type, CONFIG)[8:]:
                with self.subTest(type=ticket_type, dropped=extra):
                    code, out, _ = self.check(make_body(ticket_type, drop=(extra,)))
                    self.assertEqual((code, out), (1, f"missing: {extra}\n"))
            with self.subTest(type=ticket_type, complete=True):
                self.assertEqual(self.check(make_body(ticket_type))[0], 0)

    def test_extras_of_another_type_are_not_required(self):
        self.assertEqual(self.check(make_body("rules"))[:2], (0, ""))

    def test_type_may_carry_a_trailing_parenthesis(self):
        body = make_body("rules").replace("## Type\nrules", "## Type\nrules (CI)")
        self.assertEqual(self.check(body)[:2], (0, ""))

    def test_unknown_type(self):
        body = make_body("rules").replace("## Type\nrules", "## Type\nchore")
        code, out, _ = self.check(body)
        self.assertEqual(
            (code, out),
            (
                1,
                "unknown type 'chore'; valid types: "
                "feature, bug, docs, tidy-up, rules, test, perf\n",
            ),
        )

    def test_type_left_empty_by_stripping_is_unknown_not_skipped(self):
        for text in ("(feature)", "( feature )"):
            with self.subTest(type=text):
                body = make_body("feature", drop=("Who uses it", "Usage example"))
                body = body.replace("## Type\nfeature", f"## Type\n{text}")
                code, out, _ = self.check(body)
                self.assertEqual(code, 1)
                self.assertTrue(out.startswith(f"unknown type '{text}'"), out)

    def test_config_is_loaded_from_the_config_path(self):
        path = self.write("body.md", make_body())
        _, _, load = run_main("--body-file", path, "--config", "/x/custom.toml")
        load.assert_called_once_with("/x/custom.toml")

    def test_config_without_the_tickets_section_is_a_config_error(self):
        path = self.write("body.md", make_body())
        config = {"project": {"owners": ["quiet-node"]}}
        code, out, err, _ = run_all("--body-file", path, "--config", CONFIG_PATH, config=config)
        self.assertEqual((code, out), (2, ""))
        self.assertEqual(err.count("\n"), 1)
        self.assertTrue(err.startswith("config error: tickets: missing"), err)

    def test_unreadable_body_file_exits_2_without_a_traceback(self):
        latin1 = self.tmp / "latin1.md"
        latin1.write_bytes(b"## Goal\n\xff\xfe")
        bad = {"missing": "/nonexistent/body.md", "directory": str(self.tmp), "not utf-8": str(latin1)}
        for label, path in bad.items():
            with self.subTest(file=label):
                code, out, err, _ = run_all("--body-file", path, "--config", CONFIG_PATH)
                self.assertEqual((code, out), (2, ""))
                self.assertTrue(err.startswith("error: "), err)
                self.assertNotIn("Traceback", err)

    def test_config_error_exits_2(self):
        path = self.write("body.md", make_body())
        error = check_ticket.keel_config.ConfigError("bad config")
        err = io.StringIO()
        with (
            mock.patch.object(check_ticket.keel_config, "load_file", side_effect=error),
            contextlib.redirect_stderr(err),
        ):
            code = check_ticket.main(["--body-file", path, "--config", CONFIG_PATH])
        self.assertEqual(code, 2)
        self.assertIn("bad config", err.getvalue())


class UsageTest(unittest.TestCase):
    def test_body_file_is_required(self):
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as ctx:
                check_ticket.main(["--config", CONFIG_PATH])
        self.assertEqual(ctx.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
