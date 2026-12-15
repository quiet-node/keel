"""Structural checks for .github/workflows/pr-check.yml, the reusable workflow of the pull request checks.

The standard library has no YAML parser, so these tests read the file line by line. The workflow is
written with two-space indentation, one key per line, and `run: |` blocks.
"""

import re
import unittest
from pathlib import Path

WORKFLOW = Path(__file__).resolve().parent.parent / ".github" / "workflows" / "pr-check.yml"
PINNED = re.compile(r"^[\w.-]+/[\w.-]+@[0-9a-f]{40}(?: #.*)?$")
LOCAL_ACTION = "./base/.github/actions/keel-prepare"


def top_block(text, key):
    """Return the lines under the top-level key, up to the next top-level key."""
    lines = text.splitlines()
    start = lines.index(f"{key}:")
    block = []
    for line in lines[start + 1 :]:
        if line and not line.startswith((" ", "#")):
            break
        block.append(line)
    return block


def split_jobs(text):
    """Return {job name: its lines} for the jobs of the workflow."""
    jobs, name = {}, None
    for line in top_block(text, "jobs"):
        heading = re.match(r"^  ([A-Za-z0-9_-]+):\s*$", line)
        if heading:
            name = heading.group(1)
            jobs[name] = []
        elif name is not None:
            jobs[name].append(line)
    return jobs


def run_blocks(lines):
    """Return the text of every `run:` value, one string each, whether inline or a block scalar."""
    blocks = []
    for index, line in enumerate(lines):
        found = re.match(r"^(\s*(?:- )?)run:\s*(.*)$", line)
        if not found:
            continue
        key_column, value = len(found.group(1)), found.group(2)
        if not value.startswith(("|", ">")):
            blocks.append(value)
            continue
        body = []
        for following in lines[index + 1 :]:
            if following.strip() and len(following) - len(following.lstrip()) <= key_column:
                break
            body.append(following)
        blocks.append("\n".join(body))
    return blocks


def uses_values(lines):
    """Return the value of every `uses:` line."""
    return [m.group(1).strip() for line in lines if (m := re.match(r"^\s*(?:- )?uses:\s*(.+)$", line))]


CHECKING_JOBS = ("checks", "tidy-up")


class WorkflowTest(unittest.TestCase):
    def setUp(self):
        self.text = WORKFLOW.read_text(encoding="utf-8")
        self.jobs = split_jobs(self.text)

    def job_text(self, name):
        """Return the lines of one job as one string."""
        return "\n".join(self.jobs[name])

    def test_trigger_and_inputs(self):
        on = top_block(self.text, "on")
        self.assertEqual(re.findall(r"^  (\S+):", "\n".join(on), re.M), ["workflow_call"])
        inputs = "\n".join(on)
        self.assertRegex(inputs, r"(?m)^    inputs:\n      config_path:\n")
        for line in ("type: string", "required: false", "default: .claude/keel.toml"):
            self.assertIn(f"        {line}", inputs)
        self.assertEqual(len(re.findall(r"^      \w+:\s*$", inputs, re.M)), 1, "config_path is the only input")
        self.assertNotIn("pull_request_target", self.text)

    def test_header_comment_says_the_test_lister_runs_at_the_merge_base(self):
        header = "\n".join(self.text.splitlines()[:8])
        self.assertIn("merge base", header)
        self.assertIn("base-branch history", header)

    def test_jobs(self):
        self.assertEqual(list(self.jobs), ["checks", "head-tests", "tidy-up"])

    def test_event_text_never_interpolated_into_run(self):
        for name, lines in self.jobs.items():
            for block in run_blocks(lines):
                with self.subTest(job=name, run=block[:40]):
                    self.assertNotIn("${{", block)
        for forbidden in (
            "pull_request.title",
            "pull_request.body",
            "pull_request.head.ref",
            "pull_request.head.label",
            "github.head_ref",
        ):
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, self.text)
        for name in CHECKING_JOBS:
            invocations = [b for b in run_blocks(self.jobs[name]) if "check_pr.py" in b and "--ticket-number" not in b]
            self.assertTrue(invocations, name)
            for block in invocations:
                self.assertIn('--event-path "$GITHUB_EVENT_PATH"', block)

    def test_config_and_scripts_from_base_and_pin(self):
        for name, lines in self.jobs.items():
            text = "\n".join(lines)
            with self.subTest(job=name):
                self.assertRegex(
                    text,
                    r"repository: \$\{\{ job\.workflow_repository \}\}\n\s+ref: \$\{\{ job\.workflow_sha \}\}\n\s+path: keel\n",
                )
                self.assertRegex(text, r"ref: \$\{\{ github\.event\.pull_request\.base\.sha \}\}\n\s+path: base\n")
                self.assertRegex(text, r"ref: \$\{\{ github\.event\.pull_request\.head\.sha \}\}\n\s+path: head\n")
                self.assertEqual(text.count("actions/checkout@"), 3)
                self.assertEqual(text.count("persist-credentials: false"), 3)
                for used in uses_values(lines):
                    self.assertTrue(used == LOCAL_ACTION or PINNED.match(used), f"not pinned by hash: {used}")
                for block in run_blocks(lines):
                    for call in re.findall(r"python3 (\S+)", block):
                        self.assertTrue(call.startswith("keel/scripts/"), call)
                    if "check_pr.py" in block and "--ticket-number" not in block:
                        self.assertIn('--config-ref "$BASE_SHA"', block)
                        self.assertIn("--repo-dir base", block)
                        self.assertIn('--config "$CONFIG_PATH"', block)
                        if "--is-tidy-up" not in block:
                            self.assertIn('--base "$BASE_SHA" --head "$HEAD_SHA"', block)
        self.assertIn("CONFIG_PATH: ${{ inputs.config_path }}", self.text)

    def test_permissions_are_read_only_and_the_ticket_uses_gh_api(self):
        self.assertNotRegex(self.text, r"(?m):\s*write\s*$")
        for name in CHECKING_JOBS:
            text = self.job_text(name)
            with self.subTest(job=name):
                self.assertRegex(text, r"permissions:\n\s+contents: read\n\s+issues: read\n")
                self.assertIn('gh api "repos/${GITHUB_REPOSITORY}/issues/${number}"', text)
        head_tests = self.job_text("head-tests")
        self.assertRegex(head_tests, r"permissions:\n\s+contents: read\n\s+steps:|permissions:\n\s+contents: read\n\s+env:")
        self.assertNotIn("issues:", head_tests)
        self.assertNotIn("gh api", head_tests)

    def test_tidy_up_job_conditional(self):
        checks = self.job_text("checks")
        self.assertRegex(checks, r"outputs:\n\s+tidy_up: \$\{\{ steps\.tidy\.outputs\.tidy_up \}\}")
        self.assertIn("--is-tidy-up", checks)
        self.assertIn('>> "$GITHUB_OUTPUT"', checks)
        self.assertNotIn("commands.test_list", checks)
        self.assertNotIn("--base-tests", checks)
        condition = r"if: \$\{\{ !cancelled\(\) && needs\.checks\.outputs\.tidy_up == 'true' \}\}"
        head_tests, tidy = self.job_text("head-tests"), self.job_text("tidy-up")
        self.assertRegex(head_tests, r"needs: checks\n")
        self.assertRegex(head_tests, condition)
        self.assertRegex(tidy, r"needs: \[checks, head-tests\]\n")
        self.assertRegex(tidy, condition)
        self.assertIn('--base-tests "$RUNNER_TEMP/base-tests"', tidy)
        self.assertIn('--head-tests "$RUNNER_TEMP/head-tests-dir/head-tests.txt"', tidy)

    def test_toolchain_installed_from_base_before_any_test_list(self):
        for name in ("head-tests", "tidy-up"):
            text = self.job_text(name)
            with self.subTest(job=name):
                self.assertLess(text.index(f"uses: {LOCAL_ACTION}"), text.index("commands.test_list"))

    def test_head_tests_job_lists_at_head_and_uploads_the_list(self):
        text = self.job_text("head-tests")
        self.assertNotIn("check_pr.py", text)
        self.assertIn('(cd head && bash -c "$test_list") > "$RUNNER_TEMP/head-tests.txt"', text)
        self.assertNotIn("cd base", text)
        self.assertRegex(
            text,
            r"uses: actions/upload-artifact@[0-9a-f]{40} # v\S+\n\s+with:\n\s+name: head-tests\n"
            r"\s+path: \$\{\{ runner\.temp \}\}/head-tests\.txt\n\s+if-no-files-found: error\n\s+retention-days: 1\n",
        )
        self.assertLess(text.index("cd head"), text.index("actions/upload-artifact"))

    def test_tidy_up_job_never_runs_head_code(self):
        text = self.job_text("tidy-up")
        self.assertNotIn("cd head", text)
        self.assertRegex(
            text,
            r"uses: actions/download-artifact@[0-9a-f]{40} # v\S+\n\s+with:\n\s+name: head-tests\n"
            r"\s+path: \$\{\{ runner\.temp \}\}/head-tests-dir\n",
        )

    def test_base_tests_are_listed_at_the_merge_base(self):
        text = self.job_text("tidy-up")
        self.assertIn('merge_base=$(git -C base merge-base "$BASE_SHA" "$HEAD_SHA")', text)
        self.assertIn('git -C base worktree add --detach "$RUNNER_TEMP/merge-base-tree" "$merge_base"', text)
        self.assertIn('(cd "$RUNNER_TEMP/merge-base-tree" && bash -c "$test_list") > "$RUNNER_TEMP/base-tests"', text)
        self.assertNotIn("cd base &&", text)
        self.assertLess(text.index("git -C base fetch"), text.index("merge-base"))
        self.assertLess(text.index(f"uses: {LOCAL_ACTION}"), text.index("merge-base-tree"))
        self.assertIn('check_config.py --json "base/$CONFIG_PATH"', text)

    def test_no_script_runs_after_head_code(self):
        for name, lines in self.jobs.items():
            flat = "\n".join(run_blocks(lines))
            if "cd head" in flat:
                with self.subTest(job=name):
                    after = flat[flat.index("cd head") :]
                    self.assertNotIn("python3", after)
                    self.assertNotIn("check_pr.py", after)
                    self.assertNotIn("check_config.py", after)
                    later = lines[[i for i, line in enumerate(lines) if "cd head" in line][0] :]
                    self.assertEqual(
                        [u for u in uses_values(later) if not u.startswith("actions/upload-artifact@")], []
                    )


if __name__ == "__main__":
    unittest.main()
