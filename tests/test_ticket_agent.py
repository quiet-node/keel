"""Structural tests for agents/ticket-checker.md: the checker's frontmatter and rules."""

import sys
import unittest
from pathlib import Path

from .frontmatter import split

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import ticket_sections  # noqa: E402

AGENT = ROOT / "agents" / "ticket-checker.md"
READ_ONLY = {"Read", "Grep", "Glob"}


class AgentTest(unittest.TestCase):
    def setUp(self):
        self.fields, self.body = split(AGENT)

    def test_frontmatter_and_rules(self):
        self.assertEqual(self.fields["name"], "ticket-checker")
        self.assertTrue(self.fields["description"])
        self.assertEqual(self.fields["model"], "sonnet")
        tools = {tool.strip() for tool in self.fields["tools"].split(",")}
        self.assertTrue(tools and tools <= READ_ONLY, tools)
        for needle in (
            "ticket_sections.py",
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

    def test_verdict_is_the_first_line(self):
        self.assertRegex(self.body, r"(?i)first line")

    def test_prompt_keeps_no_second_copy_of_the_table(self):
        extras = {name for names in ticket_sections.EXTRA.values() for name in names}
        for name in extras:
            with self.subTest(section=name):
                self.assertNotIn(name, self.body)


if __name__ == "__main__":
    unittest.main()
