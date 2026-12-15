"""The contract of Keel's reusable workflows, checked in one place.

A project calls each by full commit hash and trusts them to judge its tickets and pull requests, so
what they may trigger on, read, and run is fixed here and not left to each workflow's own tests.
"""

import re
import unittest
from pathlib import Path

from tests import workflow_text as wt

WORKFLOWS = Path(__file__).resolve().parents[1] / ".github" / "workflows"
NAMES = ("ticket-check.yml", "pr-check.yml", "review-gate.yml")
PINNED_ACTION = re.compile(r"^[\w.-]+/[\w./-]+@[0-9a-f]{40}(?: #.*)?$")
EVENT_TEXT_IN_SHELL = re.compile(r"\$\{\{[^}]*github\.(?:event|head_ref)")


def event_text_in_run(text):
    """Return the run blocks of a workflow text that interpolate event text."""
    return [block for block in wt.run_blocks(text.splitlines()) if EVENT_TEXT_IN_SHELL.search(block)]


class ContractTest(unittest.TestCase):
    def workflows(self):
        """Return [(name, text)] for the reusable workflows."""
        return [(name, (WORKFLOWS / name).read_text(encoding="utf-8")) for name in NAMES]

    def test_only_trigger_is_workflow_call(self):
        for name, text in self.workflows():
            with self.subTest(workflow=name):
                self.assertEqual(wt.child_keys(wt.top_block(text, "on"), 2), ["workflow_call"])

    def test_config_path_input_is_optional_and_defaults_to_keel_toml(self):
        for name, text in self.workflows():
            with self.subTest(workflow=name):
                on = wt.top_block(text, "on")
                inputs = wt.block_under(wt.block_under(on, "workflow_call:"), "inputs:")
                self.assertIn("config_path", wt.child_keys(inputs, 6))
                config_path = wt.mapping(wt.block_under(inputs, "config_path:"))
                self.assertEqual(config_path["required"], "false")
                self.assertEqual(config_path["type"], "string")
                self.assertEqual(config_path["default"], ".claude/keel.toml")

    def test_checks_out_keel_at_the_workflow_commit_never_a_branch(self):
        for name, text in self.workflows():
            with self.subTest(workflow=name):
                for job, lines in wt.split_jobs(text).items():
                    keel_checkouts = [
                        "\n".join(step)
                        for step in wt.split_steps(lines)
                        if re.search(r"^\s+path: keel\s*$", "\n".join(step), re.M)
                    ]
                    with self.subTest(job=job):
                        self.assertEqual(len(keel_checkouts), 1, "one checkout of Keel per job")
                        self.assertRegex(keel_checkouts[0], r"(?m)^\s+repository: \$\{\{ job\.workflow_repository \}\}\s*$")
                        self.assertRegex(keel_checkouts[0], r"(?m)^\s+ref: \$\{\{ job\.workflow_sha \}\}\s*$")
                for line in text.splitlines():
                    found = re.match(r"^\s+ref:\s*(\S.*?)\s*$", line)
                    if found:
                        self.assertTrue(found.group(1).startswith("${{"), f"literal ref in: {line.strip()}")

    def test_third_party_actions_are_pinned_by_hash(self):
        for name, text in self.workflows():
            with self.subTest(workflow=name):
                values = [v for v in wt.uses_values(text.splitlines()) if not v.startswith("./")]
                self.assertTrue(values)
                for value in values:
                    self.assertRegex(value, PINNED_ACTION)

    def test_event_text_is_never_interpolated_into_a_run_block(self):
        for name, text in self.workflows():
            with self.subTest(workflow=name):
                self.assertTrue(wt.run_blocks(text.splitlines()))
                self.assertEqual(event_text_in_run(text), [])

    def test_the_interpolation_detector_catches_a_bad_sample(self):
        bad = "steps:\n  - run: echo ${{ github.event.issue.title }}\n  - run: |\n      echo '${{ github.head_ref }}'\n"
        ok = "steps:\n  - run: echo \"$TITLE\"\n    env:\n      TITLE: ${{ github.event.issue.title }}\n"
        self.assertEqual(len(event_text_in_run(bad)), 2)
        self.assertEqual(event_text_in_run(ok), [])


if __name__ == "__main__":
    unittest.main()
