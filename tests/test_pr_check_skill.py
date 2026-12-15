"""Structural checks for skills/pr-check/SKILL.md."""

import re
import unittest
from pathlib import Path

SKILL = Path(__file__).resolve().parent.parent / "skills" / "pr-check" / "SKILL.md"


class SkillTest(unittest.TestCase):
    def setUp(self):
        self.text = SKILL.read_text(encoding="utf-8")

    def test_steps_present(self):
        match = re.match(r"---\n(.*?)\n---\n", self.text, re.S)
        self.assertIsNotNone(match, "missing frontmatter")
        keys = dict(line.split(": ", 1) for line in match.group(1).splitlines())
        self.assertEqual(keys["name"], "pr-check")
        self.assertTrue(keys["description"].strip())
        self.assertNotIn(": ", keys["description"], "an unquoted YAML value cannot hold a colon and a space")
        in_order = (
            "git branch --show-current",
            "gh repo view",
            "check_pr.py",
            "--ticket-number",
            "gh api repos/",
            "--is-tidy-up",
            "--config-ref origin/",
            "git worktree add",
            "--base origin/",
            "Never push",
        )
        positions = []
        for required in in_order:
            with self.subTest(required=required):
                self.assertIn(required, self.text)
                positions.append(self.text.index(required))
        self.assertEqual(positions, sorted(positions), "steps are out of order")
        for flag in ("--title-file", "--body-file", "--branch-file", "--ticket-file", "--base-tests", "--head-tests"):
            with self.subTest(flag=flag):
                self.assertIn(flag, self.text)

    def test_pull_request_text_never_reaches_the_command_line(self):
        self.assertNotRegex(self.text, r"--(title|body|branch)\s")
        self.assertIn("never put the title, the body, or the branch in a command", self.text.lower())

    def test_the_config_ref_rule_covers_the_check_run_only(self):
        self.assertIn("Never run the checks of step 7 without `--config-ref`", self.text)

    def test_shows_every_line_and_never_pushes(self):
        self.assertIn("every line", self.text)
        self.assertNotIn("git push", self.text.replace("Never push", ""))
        self.assertNotIn("gh pr create", self.text)


if __name__ == "__main__":
    unittest.main()
