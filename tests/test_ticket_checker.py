"""Structural tests for skills/ticket/checker.md: the checker's rules."""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "shared"))

import keel_config  # noqa: E402
import ticket_sections  # noqa: E402

CHECKER = ROOT / "skills" / "ticket" / "checker.md"
FIXTURES = ROOT / "tests" / "fixtures" / "tickets"


class CheckerTest(unittest.TestCase):
    def setUp(self):
        self.body = CHECKER.read_text(encoding="utf-8")

    def test_rules(self):
        for needle in (
            "shared/ticket_sections.py",
            "order",
            "records",
            "invariants",
            "needs-decision",
            "pull_requests.size.limit",
            "slice plan",
            "3 slices",
            "PASS",
            "REWRITE",
            "OWNER",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.body)

    def test_recheck_inputs_and_scope(self):
        for needle in (
            "On a re-check",
            "your previous answer",
            "`diff -u`",
            "still open, and why it is not fixed",
            "A fixed finding gets no line.",
            "only on lines the diff changes",
            "an `OWNER` conflict anywhere",
            "Never report a new `REWRITE` finding on a line the diff does not change.",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.body)

    def test_verdict_is_the_first_line(self):
        self.assertRegex(self.body, r"(?i)first line")

    def test_prompt_keeps_no_second_copy_of_the_table(self):
        extras = {name for names in ticket_sections.EXTRA.values() for name in names}
        for name in extras:
            with self.subTest(section=name):
                self.assertNotIn(name, self.body)

    def test_fixture_tickets_have_every_section(self):
        config = keel_config.load_file(FIXTURES / "project" / ".claude" / "keel.toml")
        for path in sorted(FIXTURES.glob("*.md")):
            with self.subTest(fixture=path.name):
                body = path.read_text(encoding="utf-8")
                self.assertEqual(ticket_sections.missing_sections(body, config), [])


if __name__ == "__main__":
    unittest.main()
