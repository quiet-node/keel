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


class WorkflowTest(unittest.TestCase):
    def setUp(self):
        self.text = WORKFLOW.read_text(encoding="utf-8")
        self.jobs = split_jobs(self.text)

    def test_trigger_and_inputs(self):
        on = top_block(self.text, "on")
        self.assertEqual(re.findall(r"^  (\S+):", "\n".join(on), re.M), ["workflow_call"])
        inputs = "\n".join(on)
        self.assertRegex(inputs, r"(?m)^    inputs:\n      config_path:\n")
        for line in ("type: string", "required: false", "default: .claude/keel.toml"):
            self.assertIn(f"        {line}", inputs)
        self.assertEqual(len(re.findall(r"^      \w+:\s*$", inputs, re.M)), 1, "config_path is the only input")
        self.assertNotIn("pull_request_target", self.text)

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
        for name, lines in self.jobs.items():
            invocations = [b for b in run_blocks(lines) if "check_pr.py" in b and "--ticket-number" not in b]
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
        for name in ("checks", "tidy-up"):
            text = "\n".join(self.jobs[name])
            with self.subTest(job=name):
                self.assertRegex(text, r"permissions:\n\s+contents: read\n\s+issues: read\n")
                self.assertIn('gh api "repos/${GITHUB_REPOSITORY}/issues/${number}"', text)

    def test_tidy_up_job_conditional(self):
        checks, tidy = "\n".join(self.jobs["checks"]), "\n".join(self.jobs["tidy-up"])
        self.assertRegex(checks, r"outputs:\n\s+tidy_up: \$\{\{ steps\.tidy\.outputs\.tidy_up \}\}")
        self.assertIn("--is-tidy-up", checks)
        self.assertIn('>> "$GITHUB_OUTPUT"', checks)
        self.assertNotIn("commands.test_list", checks)
        self.assertNotIn("--base-tests", checks)
        self.assertRegex(tidy, r"needs: checks\n")
        self.assertRegex(tidy, r"if: \$\{\{ !cancelled\(\) && needs\.checks\.outputs\.tidy_up == 'true' \}\}")
        self.assertIn("commands.test_list", tidy)
        self.assertIn('--base-tests "$RUNNER_TEMP/base-tests" --head-tests "$RUNNER_TEMP/head-tests"', tidy)
        self.assertLess(tidy.index(f"uses: {LOCAL_ACTION}"), tidy.index("commands.test_list"))
        self.assertLess(tidy.index("commands.test_list"), tidy.index("--base-tests"))

    def test_test_list_command_runs_without_interpolation_at_base_and_head(self):
        tidy = [b for b in run_blocks(self.jobs["tidy-up"]) if "commands.test_list" in b][0]
        self.assertIn('(cd base && bash -c "$test_list")', tidy)
        self.assertIn('(cd head && bash -c "$test_list")', tidy)


if __name__ == "__main__":
    unittest.main()
