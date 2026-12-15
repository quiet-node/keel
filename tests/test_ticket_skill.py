"""Structural tests for skills/ticket/SKILL.md: the steps of /keel:ticket, in order."""

import unittest
from pathlib import Path

from .frontmatter import split

SKILL = Path(__file__).resolve().parents[1] / "skills" / "ticket" / "SKILL.md"

STEPS_IN_ORDER = (
    "ticket_sections.py",
    "check_issue_body.py",
    "--body-file",
    "keel:ticket-checker",
    "model: sonnet",
    "gh issue create",
)


class SkillTest(unittest.TestCase):
    def test_steps_present(self):
        fields, body = split(SKILL)
        self.assertEqual(fields["name"], "ticket")
        self.assertTrue(fields["description"])
        last = -1
        for needle in STEPS_IN_ORDER:
            with self.subTest(step=needle):
                position = body.find(needle, last + 1)
                self.assertGreater(position, last, f"{needle!r} missing or out of order")
                last = position

    def test_allowed_tools_are_pinned_to_the_steps(self):
        fields, _ = split(SKILL)
        self.assertEqual(
            fields["allowed-tools"],
            "Bash(python3 *check_issue_body.py* *), Bash(gh issue create *), Read, Write, Agent",
        )

    def test_filing_waits_for_the_owner(self):
        _, body = split(SKILL)
        self.assertRegex(body, r"(?i)only when the owner asks")


if __name__ == "__main__":
    unittest.main()
