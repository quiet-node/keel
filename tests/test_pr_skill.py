"""Structural checks for skills/pr/SKILL.md."""

import re
import unittest
from pathlib import Path

SKILL = Path(__file__).resolve().parent.parent / "skills" / "pr" / "SKILL.md"


class SkillTest(unittest.TestCase):
    def setUp(self):
        self.text = SKILL.read_text(encoding="utf-8")

    def test_frontmatter_and_steps(self):
        match = re.match(r"---\n(.*?)\n---\n", self.text, re.S)
        self.assertIsNotNone(match, "missing frontmatter")
        keys = dict(line.split(": ", 1) for line in match.group(1).splitlines())
        self.assertEqual(keys["name"], "pr")
        for required in (
            "shared/ticket_sections.py",
            'check_layout.py" --kind pr --body-file BODY',
            "Closes #<n>",
            "### Required answers",
            "/keel:pr-check",
            "Never open or edit a pull request",
        ):
            with self.subTest(required=required):
                self.assertIn(required, self.text)


if __name__ == "__main__":
    unittest.main()
