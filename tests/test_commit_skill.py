"""Structural checks for skills/commit/SKILL.md."""

import re
import unittest
from pathlib import Path

SKILL = Path(__file__).resolve().parent.parent / "skills" / "commit" / "SKILL.md"


class SkillTest(unittest.TestCase):
    def setUp(self):
        self.text = SKILL.read_text()

    def test_frontmatter_and_commands(self):
        match = re.match(r"---\n(.*?)\n---\n", self.text, re.S)
        self.assertIsNotNone(match, "missing frontmatter")
        keys = dict(line.split(": ", 1) for line in match.group(1).splitlines())
        self.assertEqual(keys["name"], "commit")
        self.assertTrue(keys["description"].strip())
        for required in (
            "git branch --show-current",
            "ticket number",
            "gh issue view",
            "differ",
            "ignoring letter case",
            "`fix (CI)` gives `fix`",
            "branches.grandfathered",
            "check_commit_title.py",
            'git commit -s -m "<title>"',
            "exactly one `-m`",
            "Never push",
            "Never amend",
            "--no-verify",
        ):
            with self.subTest(required=required):
                self.assertIn(required, self.text)
        self.assertNotIn("tickets.types", self.text)
        self.assertEqual(self.text.count("keel.toml"), 1, "the config is read once, for branches.grandfathered")
        self.assertEqual(self.text.count("git commit"), 1)
        self.assertNotIn("git push", self.text.replace("Never push", ""))


if __name__ == "__main__":
    unittest.main()
