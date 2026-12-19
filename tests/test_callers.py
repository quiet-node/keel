"""Tests for the example caller workflows in examples/callers/, which a project copies when it adopts Keel."""

import unittest
from pathlib import Path

from tests import workflow_text as wt

ROOT = Path(__file__).resolve().parents[1]
CALLERS = ROOT / "examples" / "callers"
ZEROS = "0" * 40
EXPECTED = {
    "keel-pr-check.yml": {
        "workflow": "pr-check.yml",
        "event": "pull_request",
        "types": {"opened", "edited", "synchronize", "reopened"},
        "permissions": {"contents": "read", "pull-requests": "read", "issues": "read"},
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
                self.assertEqual(wt.child_keys(on, 2), [expected["event"]])
                types = wt.mapping(wt.block_under(on, f"{expected['event']}:"))["types"]
                self.assertEqual(set(wt.flow_list(types)), expected["types"])
                self.assertEqual(wt.mapping(wt.top_block(text, "permissions")), expected["permissions"])
                jobs = wt.split_jobs(text)
                self.assertEqual(len(jobs), 1)
                (lines,) = jobs.values()
                self.assertEqual(
                    wt.uses_values(lines),
                    [f"quiet-node/keel/.github/workflows/{expected['workflow']}@{ZEROS}"],
                )

    def test_called_workflow_files_exist(self):
        for name, expected in EXPECTED.items():
            with self.subTest(file=name):
                called = ROOT / ".github" / "workflows" / expected["workflow"]
                self.assertTrue(called.is_file(), f"{called} does not exist")


if __name__ == "__main__":
    unittest.main()
