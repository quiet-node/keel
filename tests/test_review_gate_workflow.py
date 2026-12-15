"""Structural tests for .github/workflows/review-gate.yml, the reusable workflow that sets the keel/review status.

The shared contract of Keel's reusable workflows is in test_reusable_contract.py; these tests pin what
only the gate does: its permissions, when it runs, how it finds the head, when it posts, and how it
fails closed. The first step runs for real under bash, since it decides alone whether a run may post.
"""

import json
import re
import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path

from tests import workflow_text as wt

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github" / "workflows" / "review-gate.yml"
QUERY = ROOT / "scripts" / "review_gate.graphql"
REPOSITORY = "acme/ledger"
HEAD = "a" * 40
SAME_REPO = "steps.pull.outputs.same_repo == 'true'"
IN_SCOPE = "steps.scope.outputs.gate == 'true'"
FAIL_CLOSED = "if: ${{ (failure() || cancelled()) && steps.scope.outputs.gate == 'true' }}"
GATE = "github-actions[bot]"
FAKE_STATUSES = """case "$*" in *POST*) {post} ; exit 0 ;; esac
[ -f "{fail}" ] && exit 1
filter=""
while [ $# -gt 0 ]; do [ "$1" = "--jq" ] && filter="$2"; shift; done
jq -r "$filter" "{file}"
"""


def evaluate(guard, outputs, failed):
    """Evaluate a step's `if:` the way Actions does, with unset outputs as '' and failed as the job state."""
    expression = guard.removeprefix("if: ").removeprefix("${{").removesuffix("}}")
    for name in ("steps.pull.outputs.same_repo", "steps.scope.outputs.gate", "steps.pull.outputs.head"):
        expression = expression.replace(name, repr(outputs.get(name, "")))
    expression = expression.replace("failure()", repr(failed)).replace("cancelled()", "False")
    return eval(expression.replace("&&", " and ").replace("||", " or "), {})


def gate_status(state, description, creator=GATE):
    """Return one commit status as the statuses list endpoint gives it."""
    return {"context": "keel/review", "state": state, "description": description, "creator": {"login": creator}}


def text():
    """Return the workflow file's text."""
    return WORKFLOW.read_text(encoding="utf-8")


def job():
    """Return the lines of the workflow's one job."""
    jobs = wt.split_jobs(text())
    assert len(jobs) == 1, list(jobs)
    (lines,) = jobs.values()
    return lines


def steps():
    """Return each step of the job as one string."""
    return ["\n".join(step) for step in wt.split_steps(job())]


def condition(step):
    """Return the `if:` line of a step, stripped, or None."""
    found = re.search(r"(?m)^\s+if: (.*)$", step)
    return f"if: {found.group(1)}" if found else None


def run_of(step):
    """Return the dedented `run:` text of a step, ending in one newline."""
    (block,) = wt.run_blocks(step.split("\n"))
    return textwrap.dedent(block).rstrip("\n") + "\n"


def run_step(step, env, gh_body):
    """Run one step under bash with a fake `gh` whose shell body is gh_body; return (exit code, outputs, gh calls)."""
    with tempfile.TemporaryDirectory() as directory:
        tmp = Path(directory)
        (tmp / "bin").mkdir()
        fake = tmp / "bin" / "gh"
        fake.write_text(f'#!/bin/sh\necho "$*" >> "{tmp}/gh.log"\n{gh_body}\n', encoding="utf-8")
        fake.chmod(0o755)
        output = tmp / "output"
        output.touch()
        full = {"PATH": f"{tmp / 'bin'}:/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin", "GITHUB_OUTPUT": str(output),
                "GITHUB_REPOSITORY": REPOSITORY, "RUNNER_TEMP": str(tmp), **env}
        done = subprocess.run(["bash", "-e", "-c", run_of(step)], env=full, capture_output=True, text=True)
        outputs = dict(line.split("=", 1) for line in output.read_text(encoding="utf-8").splitlines())
        calls = (tmp / "gh.log").read_text(encoding="utf-8") if (tmp / "gh.log").exists() else ""
        return done.returncode, outputs, calls


def first_step(event_name, event, pull=None):
    """Run the job's first step under bash for one event and return (exit code, outputs, gh calls).

    A fake `gh` on PATH prints pull for any call and records its arguments, so the step's one
    network read is visible.
    """
    with tempfile.TemporaryDirectory() as directory:
        tmp = Path(directory)
        (tmp / "event.json").write_text(json.dumps(event), encoding="utf-8")
        (tmp / "bin").mkdir()
        fake = tmp / "bin" / "gh"
        fake.write_text(f'#!/bin/sh\necho "$*" >> "{tmp}/gh.log"\ncat "{tmp}/rest.json"\n', encoding="utf-8")
        fake.chmod(0o755)
        (tmp / "rest.json").write_text(json.dumps(pull or {}), encoding="utf-8")
        output = tmp / "output"
        output.touch()
        env = {
            "PATH": f"{tmp / 'bin'}:/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin",
            "GITHUB_EVENT_NAME": event_name,
            "GITHUB_EVENT_PATH": str(tmp / "event.json"),
            "GITHUB_OUTPUT": str(output),
            "GITHUB_REPOSITORY": REPOSITORY,
            "RUNNER_TEMP": str(tmp),
            "PR_NUMBER": "7",
        }
        done = subprocess.run(["bash", "-e", "-c", run_of(steps()[0])], env=env, capture_output=True, text=True)
        outputs = dict(line.split("=", 1) for line in output.read_text(encoding="utf-8").splitlines())
        calls = (tmp / "gh.log").read_text(encoding="utf-8") if (tmp / "gh.log").exists() else ""
        return done.returncode, outputs, calls


def pull(head_repo=REPOSITORY, head=HEAD):
    """Return a pull request as the REST API and the pull_request_target event give it."""
    return {
        "user": {"login": "acme-owner"},
        "head": {"sha": head, "repo": {"full_name": head_repo} if head_repo else None},
        "base": {"ref": "main"},
    }


class GateWorkflowTest(unittest.TestCase):
    def test_permissions_exact(self):
        self.assertEqual(wt.mapping(wt.top_block(text(), "permissions")), {"contents": "read"})
        self.assertEqual(
            wt.mapping(wt.block_under(job(), "permissions:")),
            {"contents": "read", "pull-requests": "read", "statuses": "write"},
        )

    def test_runs_only_for_pull_requests(self):
        (line,) = [line.strip() for line in job() if re.match(r"^    if:", line)]
        self.assertEqual(
            line,
            "if: ${{ github.event_name == 'pull_request_target' || "
            "(github.event_name == 'issue_comment' && github.event.issue.pull_request) }}",
        )

    def test_never_checks_out_head(self):
        self.assertNotIn("github.event.pull_request.head", text())
        checkouts = [step for step in steps() if "actions/checkout@" in step]
        self.assertEqual(len(checkouts), 2)
        refs = [re.search(r"(?m)^\s+ref: (.*)$", step).group(1) for step in checkouts]
        self.assertEqual(refs, ["${{ job.workflow_sha }}", "${{ github.event.repository.default_branch }}"])
        for block in wt.run_blocks(job()):
            with self.subTest(block=block.strip()[:40]):
                self.assertNotRegex(block, r"\b(checkout|switch|worktree|cd)\b")

    def test_default_branch_checkout_is_shallow(self):
        self.assertNotIn("fetch-depth", text())
        self.assertNotIn("git -C base fetch", text())
        (decide,) = [step for step in steps() if "review_gate.py decide" in step]
        self.assertIn('--pull-ref "refs/pull/${PR_NUMBER}/head"', run_of(decide))

    def test_first_step_reads_the_head_from_the_event_with_no_network(self):
        code, outputs, calls = first_step("pull_request_target", {"pull_request": pull()})
        self.assertEqual((code, outputs, calls), (0, {"head": HEAD, "same_repo": "true"}, ""))

    def test_first_step_reads_the_pull_request_once_for_a_comment(self):
        code, outputs, calls = first_step("issue_comment", {"issue": {"number": 7}}, pull())
        self.assertEqual((code, outputs), (0, {"head": HEAD, "same_repo": "true"}))
        self.assertEqual(calls, f"api repos/{REPOSITORY}/pulls/7\n")

    def test_fork_pull_request_is_out_of_scope(self):
        for head_repo in ("stranger/ledger", None):
            with self.subTest(head_repo=head_repo):
                code, outputs, _ = first_step("pull_request_target", {"pull_request": pull(head_repo=head_repo)})
                self.assertEqual((code, outputs), (0, {"head": HEAD, "same_repo": "false"}))

    def test_bad_head_sets_no_output(self):
        code, outputs, _ = first_step("pull_request_target", {"pull_request": pull(head="abc")})
        self.assertNotEqual(code, 0)
        self.assertEqual(outputs, {})

    def test_fork_or_non_owner_pull_request_posts_nothing(self):
        later = steps()[1:]
        self.assertTrue(later)
        for step in later:
            with self.subTest(step=step.strip().split("\n")[0]):
                guard = condition(step)
                self.assertIsNotNone(guard)
                self.assertTrue(SAME_REPO in guard or IN_SCOPE in guard, guard)
        posting = [step for step in steps() if "/statuses/" in step]
        self.assertEqual([condition(step) for step in posting], [f"if: {IN_SCOPE}", FAIL_CLOSED])

    def test_fail_closed_needs_an_established_scope(self):
        cases = (
            ({}, False),
            ({"steps.pull.outputs.same_repo": "true"}, False),
            ({"steps.pull.outputs.same_repo": "true", "steps.scope.outputs.gate": "false"}, False),
            ({"steps.pull.outputs.same_repo": "true", "steps.scope.outputs.gate": "true"}, True),
        )
        guard = condition(steps()[-1])
        for outputs, posts in cases:
            with self.subTest(outputs=outputs):
                self.assertEqual(evaluate(guard, outputs, failed=True), posts)
                self.assertFalse(evaluate(guard, outputs, failed=False))

    def test_scope_step_reads_owners_from_the_default_branch(self):
        (scope,) = [step for step in steps() if "id: scope" in step]
        self.assertEqual(condition(scope), f"if: {SAME_REPO}")
        self.assertEqual(
            run_of(scope),
            'gate=$(python3 keel/scripts/review_gate.py scope --pull "$RUNNER_TEMP/pull.json" --config "base/$CONFIG_PATH")\n'
            'echo "gate=$gate" >> "$GITHUB_OUTPUT"\n',
        )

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

    def test_posts_only_a_changed_status(self):
        (decide,) = [step for step in steps() if "review_gate.py decide" in step]
        self.assertIn("HEAD_SHA: ${{ steps.pull.outputs.head }}", decide)
        self.assertEqual(
            run_of(decide),
            'gh api --paginate --slurp "repos/${GITHUB_REPOSITORY}/commits/${HEAD_SHA}/statuses?per_page=100" > "$RUNNER_TEMP/latest.json"\n'
            'python3 keel/scripts/review_gate.py decide --pull "$RUNNER_TEMP/pull.json" --pr-file "$RUNNER_TEMP/pr.json" '
            '--latest "$RUNNER_TEMP/latest.json" --config "base/$CONFIG_PATH" --default-branch "$DEFAULT_BRANCH" '
            '--repo-dir base --default-ref HEAD --pull-ref "refs/pull/${PR_NUMBER}/head" --out "$RUNNER_TEMP/status.json"\n'
            'if [ -f "$RUNNER_TEMP/status.json" ]; then\n'
            '  gh api --method POST "repos/${GITHUB_REPOSITORY}/statuses/${HEAD_SHA}" --input "$RUNNER_TEMP/status.json" > /dev/null\n'
            "fi\n",
        )

    def run_closing(self, statuses, fail=False, post=None):
        """Run the fail-closed step on a head holding statuses, newest first, and return its gh calls.

        The fake gh runs the step's real --jq filter on statuses; fail makes its read fail, and post is
        the shell run on a POST.
        """
        with tempfile.TemporaryDirectory() as directory:
            file = Path(directory) / "statuses.json"
            file.write_text(json.dumps(statuses), encoding="utf-8")
            flag = Path(directory) / "fail"
            if fail:
                flag.touch()
            body = FAKE_STATUSES.format(post=post or "true", fail=flag, file=file)
            code, _, calls = run_step(steps()[-1], {"HEAD_SHA": HEAD}, body)
        self.assertEqual(code, 0)
        self.assertIn(f"api repos/{REPOSITORY}/commits/{HEAD}/statuses?per_page=100", calls)
        return calls

    def test_fails_closed_to_pending(self):
        closing = steps()[-1]
        self.assertEqual(condition(closing), FAIL_CLOSED)
        self.assertIn("HEAD_SHA: ${{ steps.pull.outputs.head }}", closing)
        self.assertEqual(text().count("state=pending"), 1)
        post = (
            f"api --method POST repos/{REPOSITORY}/statuses/{HEAD} -f state=pending -f context=keel/review "
            "-f description=Keel review gate could not decide this head\n"
        )
        same = gate_status("pending", "Keel review gate could not decide this head")
        cases = (
            ("an earlier success", [gate_status("success", "clean Keel review round 1 for head aaaaaaa"), same], False, True),
            ("a failed read", [same], True, True),
            ("no gate status yet", [{"context": "ci", "state": "success", "description": "ok", "creator": {"login": GATE}}], False, True),
            ("the same pending from another identity", [gate_status(same["state"], same["description"], "acme-owner")], False, True),
            ("the same pending", [same, gate_status("success", "older")], False, False),
        )
        for name, statuses, fail, posts in cases:
            with self.subTest(latest=name):
                calls = self.run_closing(statuses, fail)
                self.assertEqual(calls.endswith(post), posts, calls)

    def test_repeated_failed_runs_on_a_pending_head_post_at_most_once(self):
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory) / "state.json"
            state.write_text(json.dumps([gate_status("pending", "no Keel review round for head aaaaaaa")]), encoding="utf-8")
            pending = json.dumps([gate_status("pending", "Keel review gate could not decide this head")])
            posts = 0
            for _ in range(3):
                body = FAKE_STATUSES.format(post=f"echo '{pending}' > \"{state}\"", fail=Path(directory) / "none", file=state)
                code, _, calls = run_step(steps()[-1], {"HEAD_SHA": HEAD}, body)
                self.assertEqual(code, 0)
                posts += calls.count("--method POST")
        self.assertEqual(posts, 1)

    def test_concurrency_per_pull_request(self):
        concurrency = wt.mapping(wt.block_under(job(), "concurrency:"))
        self.assertEqual(
            concurrency["group"],
            "keel-review-gate-${{ github.repository }}-${{ github.event.pull_request.number || github.event.issue.number }}",
        )
        self.assertEqual(concurrency["cancel-in-progress"], "false")
        self.assertNotIn("none cancelled", text())

    def test_job_env(self):
        env = wt.mapping(wt.block_under(job(), "env:"))
        self.assertEqual(env["PR_NUMBER"], "${{ github.event.pull_request.number || github.event.issue.number }}")
        self.assertEqual(env["CONFIG_PATH"], "${{ inputs.config_path }}")
        self.assertEqual(env["DEFAULT_BRANCH"], "${{ github.event.repository.default_branch }}")
        self.assertEqual(env["GH_TOKEN"], "${{ github.token }}")


if __name__ == "__main__":
    unittest.main()
