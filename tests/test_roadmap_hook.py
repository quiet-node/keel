"""Tests for the SessionStart hook that tells a session to show its roadmap."""

import ast
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HOOKS = ROOT / "hooks" / "hooks.json"
SCRIPT = ROOT / "hooks" / "roadmap_reminder.py"


class HooksFileTest(unittest.TestCase):
    def test_registers_the_roadmap_and_upgrade_commands_for_every_start(self):
        config = json.loads(HOOKS.read_text(encoding="utf-8"))
        self.assertEqual(list(config["hooks"]), ["SessionStart"])
        (entry,) = config["hooks"]["SessionStart"]
        self.assertEqual(set(entry["matcher"].split("|")), {"startup", "resume", "clear", "compact"})
        roadmap, notice = entry["hooks"]
        self.assertEqual(roadmap, {"type": "command", "command": 'python3 "${CLAUDE_PLUGIN_ROOT}/hooks/roadmap_reminder.py"'})
        self.assertEqual(notice, {"type": "command", "command": 'python3 "${CLAUDE_PLUGIN_ROOT}/hooks/upgrade_notice.py"', "timeout": 10})
        self.assertTrue(SCRIPT.is_file())
        self.assertTrue((ROOT / "hooks" / "upgrade_notice.py").is_file())


class ReminderTest(unittest.TestCase):
    def run_hook(self, root):
        env = {**os.environ, "CLAUDE_PLUGIN_ROOT": root}
        return subprocess.run(
            [sys.executable, str(SCRIPT)], input="{}", capture_output=True, text=True, env=env, timeout=30
        )

    def test_prints_session_start_context_naming_the_skill_and_exits_0(self):
        done = self.run_hook("/opt/keel")
        self.assertEqual(done.returncode, 0)
        self.assertEqual(done.stderr, "")
        output = json.loads(done.stdout)["hookSpecificOutput"]
        self.assertEqual(output["hookEventName"], "SessionStart")
        text = output["additionalContext"]
        for needle in ("keel:roadmap", "first request that needs work", "exactly as printed"):
            self.assertIn(needle, text)

    def test_is_the_same_text_for_every_plugin_root(self):
        first = json.loads(self.run_hook("/opt/keel").stdout)
        second = json.loads(self.run_hook("/elsewhere").stdout)
        self.assertEqual(first, second)

    def test_imports_only_json_so_it_reads_and_writes_nothing_else(self):
        tree = ast.parse(SCRIPT.read_text(encoding="utf-8"))
        imported = {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
        self.assertEqual(imported, {"json"})
        self.assertFalse([node for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)])
        names = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
        self.assertFalse(names & {"open", "input", "exec", "eval", "__import__"})


if __name__ == "__main__":
    unittest.main()
