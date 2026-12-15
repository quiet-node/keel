"""Tests for .github/workflows/ticket-check.yml, read as text (the standard library has no YAML parser)."""

import re
import unittest
from pathlib import Path

WORKFLOW = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "ticket-check.yml"
FULL_SHA = re.compile(r"@[0-9a-f]{40}(\s|$)")


def indent_of(line):
    """Return the number of leading spaces of line."""
    return len(line) - len(line.lstrip(" "))


def block_lines(lines, header):
    """Return the lines nested under the first line equal to header after stripping."""
    for number, line in enumerate(lines):
        if line.strip() == header:
            base = indent_of(line)
            nested = []
            for following in lines[number + 1 :]:
                if following.strip() and indent_of(following) <= base:
                    break
                nested.append(following)
            return nested
    return []


def child_keys(lines, depth):
    """Return the mapping keys that sit exactly depth spaces from the left edge in lines."""
    keys = []
    for line in lines:
        found = re.match(rf"^ {{{depth}}}([\w.-]+):", line)
        if found:
            keys.append(found.group(1))
    return keys


def run_blocks(text):
    """Return the command text of every `run:` step in a workflow text."""
    lines = text.splitlines()
    blocks = []
    for number, line in enumerate(lines):
        found = re.match(r"^(\s*)(- )?run:\s*(.*)$", line)
        if not found:
            continue
        key_column = len(found.group(1)) + (2 if found.group(2) else 0)
        value = found.group(3)
        if not re.fullmatch(r"[|>][+-]?", value):
            blocks.append(value)
            continue
        body = []
        for following in lines[number + 1 :]:
            if following.strip() and indent_of(following) <= key_column:
                break
            body.append(following)
        blocks.append("\n".join(body))
    return blocks


class WorkflowTest(unittest.TestCase):
    def setUp(self):
        self.text = WORKFLOW.read_text(encoding="utf-8")
        self.lines = self.text.splitlines()

    def test_trigger_inputs_and_permissions(self):
        on = block_lines(self.lines, "on:")
        self.assertEqual(child_keys(on, 2), ["workflow_call"])
        inputs = block_lines(on, "inputs:")
        self.assertEqual(child_keys(inputs, 6), ["config_path"])
        config_path = "\n".join(block_lines(inputs, "config_path:"))
        self.assertRegex(config_path, r"required:\s*false")
        self.assertRegex(config_path, r"type:\s*string")
        self.assertRegex(config_path, r"(?m)default:\s*\.claude/keel\.toml\s*$")
        permissions = block_lines(self.lines, "permissions:")
        granted = dict(re.findall(r"^\s+([\w-]+):\s*(\S+)\s*$", "\n".join(permissions), re.M))
        self.assertEqual(granted, {"contents": "read", "issues": "write"})
        self.assertEqual(self.text.count("permissions:"), 1)

    def test_issue_text_never_interpolated_into_run(self):
        blocks = run_blocks(self.text)
        self.assertTrue(blocks)
        for block in blocks:
            with self.subTest(run=block[:40]):
                self.assertNotIn("github.event.issue", block)
                self.assertNotIn("${{", block)

    def test_detector_sees_interpolation_in_a_run_block(self):
        bad = "steps:\n  - run: echo ${{ github.event.issue.title }}\n  - name: x\n    run: |\n      echo '${{ github.event.issue.body }}'\n"
        blocks = run_blocks(bad)
        self.assertEqual(len(blocks), 2)
        self.assertTrue(all("github.event.issue" in block for block in blocks))

    def test_scripts_come_from_pinned_keel_checkout(self):
        self.assertRegex(self.text, r"repository:\s*\$\{\{ job\.workflow_repository \}\}")
        self.assertRegex(self.text, r"ref:\s*\$\{\{ job\.workflow_sha \}\}")
        self.assertRegex(self.text, r"(?m)path:\s*keel\s*$")
        script = [b for b in run_blocks(self.text) if "check_issue_body.py" in b]
        self.assertEqual(len(script), 1)
        self.assertIn("keel/scripts/check_issue_body.py", script[0])
        self.assertIn('--event-path "$GITHUB_EVENT_PATH"', script[0])
        self.assertNotIn("github.workspace", self.text)

    def test_config_comes_from_the_callers_default_branch(self):
        self.assertRegex(self.text, r"repository:\s*\$\{\{ github\.repository \}\}")
        self.assertRegex(self.text, r"ref:\s*\$\{\{ github\.event\.repository\.default_branch \}\}")
        self.assertRegex(self.text, r"sparse-checkout:\s*\$\{\{ inputs\.config_path \}\}")
        script = [b for b in run_blocks(self.text) if "check_issue_body.py" in b][0]
        self.assertRegex(script, r'--config "project/\$CONFIG_PATH"')

    def test_labels_are_created_then_applied_with_gh(self):
        apply = [b for b in run_blocks(self.text) if "gh issue edit" in b]
        self.assertEqual(len(apply), 1)
        block = apply[0]
        self.assertIn("gh label create", block)
        self.assertIn("--force", block)
        self.assertLess(block.index("gh label create"), block.index("--add-label"))
        self.assertIn("--remove-label", block)

    def test_label_is_created_with_a_fixed_color(self):
        creates = re.findall(r"gh label create .*", self.text)
        self.assertEqual(len(creates), 1)
        self.assertRegex(creates[0], r"--force\b")
        self.assertRegex(creates[0], r"--color [0-9a-f]{6}\b")

    def test_actions_are_pinned_by_full_commit_hash(self):
        uses = [line for line in self.lines if re.match(r"^\s*(- )?uses:", line)]
        self.assertTrue(uses)
        for line in uses:
            with self.subTest(line=line.strip()):
                self.assertRegex(line, FULL_SHA)

    def test_checkouts_keep_no_credentials(self):
        checkouts = self.text.count("actions/checkout@")
        self.assertEqual(checkouts, 2)
        self.assertEqual(len(re.findall(r"persist-credentials:\s*false", self.text)), checkouts)


if __name__ == "__main__":
    unittest.main()
