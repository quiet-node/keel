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
            "--json body,labels",
            "--ticket-type --ticket-file <cfg>/ticket.json",
            "branches.grandfathered",
            "the pull request's base branch",
            "gh pr view --json baseRefName --jq .baseRefName",
            "when no pull request exists for the branch, the default branch",
            "gh repo view --json defaultBranchRef --jq .defaultBranchRef.name",
            "git fetch origin <base>",
            "git show origin/<base>:.claude/keel.toml > <cfg>/.claude/keel.toml",
            'check_commit_title.py" --project-dir <cfg> --title "<title>"',
            'git commit -s -m "<title>"',
            "exactly one `-m`",
            "Never push",
            "Never amend",
            "--no-verify",
        ):
            with self.subTest(required=required):
                self.assertIn(required, self.text)
        self.assertNotIn("tickets.types", self.text)
        self.assertNotIn("config on the default branch", self.text)
        self.assertNotIn("origin/$(", self.text)
        self.assertEqual(self.text.count("git show"), 1, "the base config is read once, for branches.grandfathered and the scopes")
        self.assertEqual(self.text.count("git commit"), 1)
        self.assertNotIn("git push", self.text.replace("Never push", ""))


if __name__ == "__main__":
    unittest.main()
