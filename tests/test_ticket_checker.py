"""Structural tests for skills/ticket/checker.md: the checker's rules."""

import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CHECKER = ROOT / "skills" / "ticket" / "checker.md"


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
        for name in ("Decision needed", "Acceptance criteria", "Out of scope", "What changed"):
            with self.subTest(section=name):
                self.assertNotIn(name, self.body)


if __name__ == "__main__":
    unittest.main()
