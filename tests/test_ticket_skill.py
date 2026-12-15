"""Structural tests for skills/ticket/SKILL.md: the steps of /keel:ticket, in order."""

import re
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
            "Bash(python3 *check_issue_body.py* *), Bash(diff -u *), Bash(gh issue create *), Read, Write, Agent",
        )

    def test_at_most_three_passes(self):
        _, body = split(SKILL)
        step4 = re.search(r"^4\. .*?(?=^5\. )", body, re.S | re.M).group(0)
        self.assertIn("at most 3 checker passes", step4)
        self.assertIn("When the third pass still answers `REWRITE`, start no fourth pass", step4)
        self.assertIn("files it as is or asks for a rewrite", step4)

    def test_recheck_passes_previous_answer_and_diff(self):
        _, body = split(SKILL)
        step3 = re.search(r"^3\. .*?(?=^4\. )", body, re.S | re.M).group(0)
        self.assertIn("diff -u", step3)
        self.assertIn("the checker's previous answer", step3)

    def test_spec_states_the_pass_limit(self):
        spec = (SKILL.parents[2] / "SPEC.md").read_text(encoding="utf-8")
        layer = spec[spec.index("### 3.5 Enforcement, layer 1"):spec.index("## 4. Pull requests")]
        self.assertIn("`/keel:ticket` runs at most three passes", layer)
        self.assertIn("files it as is or asks for a rewrite", layer)
        self.assertIn("unless the owner filed it as is after the third pass", layer)

    def test_filing_waits_for_the_owner(self):
        _, body = split(SKILL)
        self.assertRegex(body, r"(?i)only when the owner asks")


if __name__ == "__main__":
    unittest.main()
