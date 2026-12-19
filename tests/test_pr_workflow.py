"""Structural checks for .github/workflows/pr-check.yml, the reusable workflow of the pull request check.

The standard library has no YAML parser, so these tests read the file line by line. The workflow is
written with two-space indentation, one key per line, and `run: |` blocks.
"""

import re
import unittest
from pathlib import Path

from tests import workflow_text as wt

WORKFLOW = Path(__file__).resolve().parent.parent / ".github" / "workflows" / "pr-check.yml"


class WorkflowTest(unittest.TestCase):
    def setUp(self):
        self.text = WORKFLOW.read_text(encoding="utf-8")
        self.jobs = wt.split_jobs(self.text)

    def test_trigger_takes_no_inputs(self):
        on = wt.top_block(self.text, "on")
        self.assertEqual(wt.child_keys(on, 2), ["workflow_call"])
        self.assertEqual([line for line in wt.block_under(on, "workflow_call:") if line.strip()], [])
        self.assertNotIn("inputs", self.text)

    def test_header_comment_says_the_config_comes_from_the_base_commit(self):
        header = "\n".join(self.text.splitlines()[:4])
        self.assertIn("config comes from the base commit", header)
        self.assertIn("never runs its code", header)

    def test_runs_only_the_pull_request_check(self):
        self.assertEqual(list(self.jobs), ["check"])
        blocks = wt.run_blocks(self.jobs["check"])
        self.assertEqual(len(blocks), 3)
        self.assertEqual(sum('"$CHECK"' in block for block in blocks), 2)

    def test_event_text_never_interpolated_into_run(self):
        for block in wt.run_blocks(self.jobs["check"]):
            with self.subTest(run=block[:40]):
                self.assertNotIn("${{", block)
        for forbidden in ("pull_request.title", "pull_request.body", "pull_request.head.ref", "github.head_ref"):
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, self.text)

    def test_check_reads_the_event_and_judges_base_against_head(self):
        (run,) = [b for b in wt.run_blocks(self.jobs["check"]) if '"$CHECK"' in b and "--ticket-number" not in b]
        self.assertIn('--event-path "$GITHUB_EVENT_PATH" --repo-dir base --base "$BASE_SHA" --head "$HEAD_SHA"', run)
        self.assertNotIn("--config", run)
        self.assertIn("BASE_SHA: ${{ github.event.pull_request.base.sha }}", self.text)
        self.assertIn("HEAD_SHA: ${{ github.event.pull_request.head.sha }}", self.text)

    def test_checks_out_keel_base_and_head(self):
        text = "\n".join(self.jobs["check"])
        self.assertRegex(
            text,
            r"repository: \$\{\{ job\.workflow_repository \}\}\n\s+ref: \$\{\{ job\.workflow_sha \}\}\n\s+path: keel\n",
        )
        self.assertRegex(text, r"ref: \$\{\{ github\.event\.pull_request\.base\.sha \}\}\n\s+path: base\n")
        self.assertRegex(text, r"ref: \$\{\{ github\.event\.pull_request\.head\.sha \}\}\n\s+path: head\n")

    def test_the_ticket_is_fetched_with_gh_api(self):
        text = "\n".join(self.jobs["check"])
        self.assertIn('gh api "repos/$GITHUB_REPOSITORY/issues/$n"', text)
        self.assertTrue(re.search(r"GH_TOKEN: \$\{\{ github\.token \}\}", text))


if __name__ == "__main__":
    unittest.main()
