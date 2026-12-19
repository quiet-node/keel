"""Structural tests for skills/ticket/checker.md: the checker's rules."""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "shared"))

import ticket_sections  # noqa: E402

CHECKER = ROOT / "skills" / "ticket" / "checker.md"
FIXTURES = ROOT / "tests" / "fixtures" / "tickets"


class CheckerTest(unittest.TestCase):
    def setUp(self):
        self.body = CHECKER.read_text(encoding="utf-8")

    def test_rules(self):
        for needle in ("shared/ticket_sections.py", "**Filled.**", "**One thing.**", "`PASS`", "`REWRITE`"):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.body)

    def test_dropped_rules_stay_dropped(self):
        for needle in (
            "OWNER",
            "records",
            "invariants",
            "needs-decision",
            "slice plan",
            "re-check",
            "diff -u",
            "keel.toml",
            "Must not break",
        ):
            with self.subTest(needle=needle):
                self.assertNotIn(needle, self.body)

    def test_verdict_is_the_first_line(self):
        self.assertRegex(self.body, r"(?i)first line")

    def test_prompt_keeps_no_second_copy_of_the_table(self):
        extras = {name for names in ticket_sections.EXTRA.values() for name in names}
        for name in extras:
            with self.subTest(section=name):
                self.assertNotIn(name, self.body)

    def test_fixture_tickets_have_every_section(self):
        for path in sorted(FIXTURES.glob("*.md")):
            with self.subTest(fixture=path.name):
                body = path.read_text(encoding="utf-8")
                self.assertEqual(ticket_sections.missing_sections(body), [])

    def test_one_complete_fixture_per_type(self):
        for ticket_type in ticket_sections.TYPES:
            with self.subTest(type=ticket_type):
                self.assertTrue((FIXTURES / f"ok-{ticket_type}.md").is_file())


if __name__ == "__main__":
    unittest.main()
