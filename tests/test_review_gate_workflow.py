"""Structural tests for .github/workflows/review-gate.yml, the reusable workflow that sets the keel/review status.

The shared contract of Keel's reusable workflows is in test_reusable_contract.py; these tests pin what
only the gate does: its permissions, when it runs, how it reads the head, and where it posts.
"""

import re
import unittest
from pathlib import Path

from tests import workflow_text as wt

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github" / "workflows" / "review-gate.yml"
QUERY = ROOT / "scripts" / "review_gate.graphql"


def text():
    """Return the workflow file's text."""
    return WORKFLOW.read_text(encoding="utf-8")


def job():
    """Return the lines of the workflow's one job."""
    jobs = wt.split_jobs(text())
    assert len(jobs) == 1, list(jobs)
    (lines,) = jobs.values()
    return lines


class GateWorkflowTest(unittest.TestCase):
    def test_permissions_exact(self):
        self.assertEqual(wt.mapping(wt.top_block(text(), "permissions")), {"contents": "read"})
        self.assertEqual(
            wt.mapping(wt.block_under(job(), "permissions:")),
            {"contents": "read", "pull-requests": "read", "statuses": "write"},
        )

    def test_runs_only_for_pull_requests(self):
        (condition,) = [line.strip() for line in job() if re.match(r"^    if:", line)]
        self.assertEqual(
            condition,
            "if: ${{ github.event_name == 'pull_request_target' || "
            "(github.event_name == 'issue_comment' && github.event.issue.pull_request) }}",
        )

    def test_never_checks_out_head(self):
        self.assertNotIn("github.event.pull_request.head", text())
        checkouts = [
            "\n".join(step) for step in wt.split_steps(job()) if any("actions/checkout@" in line for line in step)
        ]
        self.assertEqual(len(checkouts), 2)
        refs = [re.search(r"(?m)^\s+ref: (.*)$", step).group(1) for step in checkouts]
        self.assertEqual(refs, ["${{ job.workflow_sha }}", "${{ github.event.repository.default_branch }}"])

    def test_fetches_head_as_objects_only(self):
        runs = wt.run_blocks(job())
        fetches = [block for block in runs if "refs/pull/" in block]
        self.assertEqual(
            [block.strip() for block in fetches],
            ['git -C base fetch --no-tags origin "+refs/pull/${PR_NUMBER}/head:refs/keel/pull-head"'],
        )
        for block in runs:
            with self.subTest(block=block.strip()[:40]):
                self.assertNotRegex(block, r"\b(checkout|switch|worktree|cd)\b")
                if block not in fetches:
                    self.assertNotIn("refs/keel/pull-head", block)

    def test_reads_comments_with_their_editors(self):
        query = QUERY.read_text(encoding="utf-8")
        for field in ("$endCursor: String", "headRefOid", "comments(first: 100, after: $endCursor)",
                      "pageInfo { hasNextPage endCursor }", "author { login }", "editor { login }",
                      "userContentEdits(first: 100) { totalCount nodes { editor { login } } }", "body", "url"):
            with self.subTest(field=field):
                self.assertIn(field, query)
        self.assertEqual(query.count("pageInfo"), 1)
        (read,) = [block for block in wt.run_blocks(job()) if "gh api graphql" in block]
        self.assertIn("--paginate --slurp", read)
        self.assertIn("-F query=@keel/scripts/review_gate.graphql", read)
        self.assertIn('-F number="$PR_NUMBER"', read)

    def test_posts_status_from_file(self):
        (post,) = [block for block in wt.run_blocks(job()) if "review_gate.py decide" in block]
        self.assertIn(
            'head=$(python3 keel/scripts/review_gate.py decide --pr-file "$RUNNER_TEMP/pr.json" --config "base/$CONFIG_PATH" '
            '--repo-dir base --default-ref HEAD --out "$RUNNER_TEMP/status.json")',
            post,
        )
        self.assertIn('gh api --method POST "repos/${GITHUB_REPOSITORY}/statuses/${head}" --input "$RUNNER_TEMP/status.json"', post)

    def test_sets_pending_before_deciding(self):
        runs = wt.run_blocks(job())
        (pending,) = [index for index, block in enumerate(runs) if "state=pending" in block]
        (fetch,) = [index for index, block in enumerate(runs) if "refs/pull/" in block]
        (final,) = [index for index, block in enumerate(runs) if "review_gate.py decide" in block]
        self.assertLess(pending, fetch)
        self.assertLess(fetch, final)
        self.assertIn('head=$(python3 keel/scripts/review_gate.py head --pr-file "$RUNNER_TEMP/pr.json")', runs[pending])
        self.assertIn(
            'gh api --method POST "repos/${GITHUB_REPOSITORY}/statuses/${head}" -f state=pending -f context=keel/review '
            '-f description="Keel review gate is checking this head" > /dev/null',
            runs[pending],
        )

    def test_concurrency_per_pull_request(self):
        concurrency = wt.mapping(wt.block_under(job(), "concurrency:"))
        self.assertEqual(
            concurrency["group"],
            "keel-review-gate-${{ github.repository }}-${{ github.event.pull_request.number || github.event.issue.number }}",
        )
        self.assertEqual(concurrency["cancel-in-progress"], "false")

    def test_pull_request_number_comes_from_the_event_number_only(self):
        env = wt.mapping(wt.block_under(job(), "env:"))
        self.assertEqual(env["PR_NUMBER"], "${{ github.event.pull_request.number || github.event.issue.number }}")
        self.assertEqual(env["CONFIG_PATH"], "${{ inputs.config_path }}")
        self.assertEqual(env["GH_TOKEN"], "${{ github.token }}")


if __name__ == "__main__":
    unittest.main()
