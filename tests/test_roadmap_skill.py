"""Structural checks for skills/roadmap/SKILL.md and its place in docs/commands.md."""

import unittest
from pathlib import Path

from tests import frontmatter
from tests.test_adoption_docs import DOCS, section

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "skills" / "roadmap" / "SKILL.md"


class SkillTest(unittest.TestCase):
    def setUp(self):
        self.fields, self.body = frontmatter.split(SKILL)

    def test_frontmatter(self):
        self.assertEqual(self.fields["name"], "roadmap")
        self.assertTrue(self.fields["description"])

    def test_body_holds_the_rules_and_the_command(self):
        for needle in (
            'python3 "${CLAUDE_PLUGIN_ROOT}/skills/roadmap/roadmap.py"',
            "<<'KEEL_ROADMAP'",
            "exactly as printed",
            "You decide every item",
            "Roadmap for item",
            "the project's name",
            "Give the steps of",
            "asks for more on one item",
            "Asked",
            "a single line",
            "what the user can act on now",
            "no ticket is assumed",
            "exit 1",
        ):
            self.assertIn(needle, self.body)

    def test_body_names_the_json_fields(self):
        for field in ('"name"', '"asked"', '"items"', '"title"', '"state"', '"who"', '"steps"'):
            self.assertIn(field, self.body)


class CommandsPageTest(unittest.TestCase):
    def test_the_page_documents_the_command_and_its_start_of_session_hook(self):
        text = section(DOCS["commands"], "## `/keel:roadmap`")
        for needle in ("roadmap", "SessionStart", "first request", "Roadmap", "🔴", "🟡"):
            self.assertIn(needle, text)


if __name__ == "__main__":
    unittest.main()
