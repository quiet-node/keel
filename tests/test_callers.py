"""Tests for the caller workflow in skills/pr-check/, which a project copies when it adopts Keel.

The caller runs on pull_request_target, so GitHub runs the default branch's copy of it and a pull
request cannot edit its own check. That trigger is safe only while no step runs pull request code,
no secret reaches pull request code, credentials are not kept, permissions are least privilege, and every action is
pinned by full hash; SafetyTest holds both the caller and the reusable workflow to that.
"""

import re
import unittest
from pathlib import Path

from tests import workflow_text as wt

ROOT = Path(__file__).resolve().parents[1]
CALLER = ROOT / "skills" / "pr-check" / "keel-pr-check.yml"
REUSABLE = ROOT / ".github" / "workflows" / "pr-check.yml"
ZEROS = "0" * 40
PINNED = re.compile(r"^[\w.-]+/[\w./-]+@[0-9a-f]{40}(?: #.*)?$")
ALLOWED_PERMISSIONS = {"contents": "read", "issues": "read"}
FETCH_HEAD = "git -C base fetch --no-tags ../head HEAD"


class CallerTest(unittest.TestCase):
    def setUp(self):
        self.text = CALLER.read_text(encoding="utf-8")

    def test_runs_on_pull_request_target_so_a_pull_request_cannot_edit_its_check(self):
        on = wt.top_block(self.text, "on")
        self.assertEqual(wt.child_keys(on, 2), ["pull_request_target"])
        types = wt.mapping(wt.block_under(on, "pull_request_target:"))["types"]
        self.assertEqual(set(wt.flow_list(types)), {"opened", "edited", "synchronize", "reopened"})
        self.assertNotRegex(self.text, r"(?m)^\s+pull_request:")

    def test_calls_the_reusable_workflow_pinned_by_hash(self):
        jobs = wt.split_jobs(self.text)
        self.assertEqual(len(jobs), 1)
        (lines,) = jobs.values()
        self.assertEqual(wt.uses_values(lines), [f"quiet-node/keel/.github/workflows/pr-check.yml@{ZEROS}"])
        self.assertTrue(REUSABLE.is_file())
        self.assertEqual(wt.split_steps(lines), [], "the caller runs no step of its own")


class SafetyTest(unittest.TestCase):
    """The properties that make pull_request_target safe, on the caller and the reusable workflow."""

    def files(self):
        """Return [(name, text)] of the caller and the reusable workflow."""
        return [(path.name, path.read_text(encoding="utf-8")) for path in (CALLER, REUSABLE)]

    def test_no_secret_is_used(self):
        for name, text in self.files():
            with self.subTest(file=name):
                self.assertNotIn("secrets", text)

    def test_the_token_is_used_only_to_fetch_the_ticket(self):
        _, text = self.files()[1]
        (lines,) = wt.split_jobs(text).values()
        using = [step for step in wt.split_steps(lines) if "github.token" in "\n".join(step)]
        self.assertEqual(len(using), 1)
        self.assertIn("gh api", "\n".join(using[0]))
        self.assertNotIn("github.token", self.files()[0][1])

    def test_permissions_are_least_privilege(self):
        for name, text in self.files():
            with self.subTest(file=name):
                self.assertIn("permissions: {}", text.splitlines(), "top-level permissions grant nothing")
                for job, lines in wt.split_jobs(text).items():
                    granted = wt.mapping(wt.block_under(lines, "permissions:"))
                    self.assertEqual(granted, ALLOWED_PERMISSIONS, job)
                self.assertNotRegex(text, r"(?m):\s*write\s*$")
                self.assertNotIn("write-all", text)

    def test_credentials_are_never_kept(self):
        _, text = self.files()[1]
        (lines,) = wt.split_jobs(text).values()
        checkouts = [step for step in wt.split_steps(lines) if "actions/checkout@" in "\n".join(step)]
        self.assertEqual(len(checkouts), 3)
        for step in checkouts:
            self.assertIn("persist-credentials: false", "\n".join(step))

    def test_every_action_is_pinned_by_full_hash(self):
        for name, text in self.files():
            values = wt.uses_values(text.splitlines())
            self.assertTrue(values)
            for value in values:
                with self.subTest(file=name, uses=value):
                    self.assertRegex(value, PINNED)
                    self.assertFalse(value.startswith("./"))

    def test_no_step_runs_pull_request_code(self):
        _, text = self.files()[1]
        self.assertNotIn("working-directory", text)
        self.assertIn("      CHECK: keel/skills/pr-check/check_pr.py", text.splitlines())
        blocks = wt.run_blocks(text.splitlines())
        self.assertTrue(blocks)
        for block in blocks:
            for target in re.findall(r"python3 (\S+)", block):
                with self.subTest(target=target):
                    self.assertEqual(target, '"$CHECK"')

    def test_the_head_checkout_is_only_an_object_source(self):
        _, text = self.files()[1]
        mentions = [line.strip() for line in text.splitlines() if re.search(r"(?<![\w.$-])head(?![\w.-])", line)]
        self.assertEqual(sorted(mentions), sorted(["path: head", f"- run: {FETCH_HEAD}"]))


if __name__ == "__main__":
    unittest.main()
