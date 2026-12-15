"""Tests for the /keel:config skill file."""

import fnmatch
import re
import unittest
from pathlib import Path

SKILL = Path(__file__).resolve().parents[1] / "skills" / "config" / "SKILL.md"


class ConfigSkill(unittest.TestCase):
    def test_allowed_tools_rule_matches_the_command_the_skill_runs(self):
        text = SKILL.read_text(encoding="utf-8")
        rule = re.search(r"^allowed-tools: Bash\((.*)\)$", text, re.M).group(1)
        command = re.search(r"^python3 .*$", text, re.M).group(0)
        command = command.replace("${CLAUDE_PLUGIN_ROOT}", "/cache/keel/abc123")
        command = command.replace("${CLAUDE_PROJECT_DIR}", "/work/project")
        self.assertTrue(fnmatch.fnmatchcase(command, rule), f"{rule!r} vs {command!r}")

    def test_allowed_tools_rule_does_not_cover_other_scripts(self):
        text = SKILL.read_text(encoding="utf-8")
        rule = re.search(r"^allowed-tools: Bash\((.*)\)$", text, re.M).group(1)
        self.assertFalse(fnmatch.fnmatchcase("python3 /tmp/evil.py --json x", rule))


if __name__ == "__main__":
    unittest.main()
