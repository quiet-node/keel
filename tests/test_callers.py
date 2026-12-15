"""Tests for the example caller workflows in examples/callers/, which a project copies when it adopts Keel."""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests import workflow_text as wt

ROOT = Path(__file__).resolve().parents[1]
CALLERS = ROOT / "examples" / "callers"
PIN = ROOT / "scripts" / "pin.py"
ZEROS = "0" * 40
EXPECTED = {
    "keel-ticket-check.yml": {
        "workflow": "ticket-check.yml",
        "events": {"issues": {"opened", "edited"}},
        "permissions": {"contents": "read", "issues": "write"},
    },
    "keel-pr-check.yml": {
        "workflow": "pr-check.yml",
        "events": {"pull_request": {"opened", "edited", "synchronize", "reopened"}},
        "permissions": {"contents": "read", "pull-requests": "read", "issues": "read"},
    },
    "keel-review-gate.yml": {
        "workflow": "review-gate.yml",
        "events": {
            "pull_request_target": {"opened", "reopened", "synchronize", "edited"},
            "issue_comment": {"created", "edited", "deleted"},
        },
        "permissions": {"contents": "read", "pull-requests": "read", "statuses": "write"},
    },
}


class CallerTest(unittest.TestCase):
    def read(self, name):
        return (CALLERS / name).read_text(encoding="utf-8")

    def test_triggers_and_permissions(self):
        for name, expected in EXPECTED.items():
            with self.subTest(file=name):
                text = self.read(name)
                on = wt.top_block(text, "on")
                self.assertEqual(wt.child_keys(on, 2), list(expected["events"]))
                for event, expected_types in expected["events"].items():
                    types = wt.mapping(wt.block_under(on, f"{event}:"))["types"]
                    self.assertEqual(set(wt.flow_list(types)), expected_types)
                self.assertEqual(wt.mapping(wt.top_block(text, "permissions")), expected["permissions"])
                jobs = wt.split_jobs(text)
                self.assertEqual(len(jobs), 1)
                (lines,) = jobs.values()
                self.assertEqual(
                    wt.uses_values(lines),
                    [f"quiet-node/keel/.github/workflows/{expected['workflow']}@{ZEROS}"],
                )

    def test_prepare_action_is_an_empty_composite(self):
        text = (CALLERS / "keel-prepare" / "action.yml").read_text(encoding="utf-8")
        runs = wt.mapping(wt.top_block(text, "runs"))
        self.assertEqual(runs["using"], "composite")
        self.assertEqual(runs["steps"], "[]")

    def test_examples_pass_pin_check(self):
        with tempfile.TemporaryDirectory() as tmp:
            workflows = Path(tmp) / ".github" / "workflows"
            workflows.mkdir(parents=True)
            for name in EXPECTED:
                (workflows / name).write_bytes((CALLERS / name).read_bytes())
            result = subprocess.run(
                [sys.executable, str(PIN), "check", tmp], capture_output=True, text=True, check=False
            )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(ZEROS, result.stdout)

    def test_called_workflow_files_exist(self):
        for name, expected in EXPECTED.items():
            with self.subTest(file=name):
                called = ROOT / ".github" / "workflows" / expected["workflow"]
                self.assertTrue(called.is_file(), f"{called} does not exist")


if __name__ == "__main__":
    unittest.main()
