"""Structural tests for skills/review/SKILL.md: the steps of /keel:review, in order.

These pin the rules the skill states, not whether an agent follows them.
"""

import contextlib
import io
import re
import sys
import unittest
from pathlib import Path

from .frontmatter import split

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "skills" / "review" / "SKILL.md"
sys.path.insert(0, str(ROOT / "skills" / "review"))

import review  # noqa: E402

STEPS_IN_ORDER = (
    "git show origin/<default>:.claude/keel.toml > <tmp>/keel.toml",
    "--json number,body,headRefOid,baseRefName,isCrossRepository,comments > <tmp>/pr.json",
    'review.py" plan',
    "git worktree add --detach <tmp>/head <head>",
    "`model` set explicitly to the seat's `model` in the plan, never a fork and never an inherited model",
    'review.py" verify-prompt',
    "`model: opus`, never a fork",
    'review.py" finish',
    "gh pr comment <n> --repo <repo> --body-file <tmp>/round.md",
    "git worktree remove --force <tmp>/head",
)

BANNED = re.compile(r"[\u2013\u2014]|record-only|--record|round_comment|review_panel|bagang|ADR-", re.I)


def body():
    """Return the body of SKILL.md, without its frontmatter."""
    return split(SKILL)[1]


def help_text(argv):
    """Return what review.main prints for argv, such as ["plan", "--help"]."""
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.suppress(SystemExit):
        review.main(argv)
    return out.getvalue()


def command_blocks(text, script):
    """Return the fenced code blocks of text that run script."""
    return [block for block in re.findall(r"```[^\n]*\n(.*?)```", text, re.S) if script in block]


class SkillTest(unittest.TestCase):
    def test_steps_present_in_order(self):
        fields, text = split(SKILL)
        self.assertEqual(fields["name"], "review")
        self.assertTrue(fields["description"])
        last = -1
        for needle in STEPS_IN_ORDER:
            with self.subTest(step=needle):
                position = text.find(needle, last + 1)
                self.assertGreater(position, last, f"{needle!r} missing or out of order")
                last = position

    def test_allowed_tools_only_read(self):
        fields, _ = split(SKILL)
        self.assertEqual(
            fields["allowed-tools"].split(", "),
            [
                "Bash(mktemp -d)",
                "Bash(git status --porcelain)",
                "Bash(git rev-parse *)",
                "Bash(gh repo view --json nameWithOwner,defaultBranchRef)",
                "Bash(gh api user --jq .login)",
                "Read",
                "Agent",
            ],
        )

    def test_every_agent_gets_an_explicit_model(self):
        text = body()
        self.assertEqual(text.count("`subagent_type: general-purpose`"), 2)
        self.assertIn("never a fork and never an inherited model", text)
        self.assertIn("`model: opus`, never a fork", text)

    def test_posts_only_from_a_file(self):
        text = body()
        posts = re.findall(r"`(gh pr comment [^`]*)`", text)
        self.assertEqual(posts, ["gh pr comment <n> --repo <repo> --body-file <tmp>/round.md"])
        self.assertIn("never use `--edit-last` or `--delete-last`", text)

    def test_lead_never_decides(self):
        text = body()
        self.assertIn("The lead never computes a result and never reads the diff, the pull request body", text)
        self.assertIn("Read only `baseRefName` and `headRefOid`", text)

    def test_plan_flags_exist(self):
        (block,) = command_blocks(body(), 'review.py" plan')
        used = set(re.findall(r"--[a-z][a-z-]*", block))
        self.assertEqual(used, {"--config", "--pr", "--login", "--base", "--repo", "--out"})
        self.assertLessEqual(used, set(re.findall(r"--[a-z][a-z-]*", help_text(["plan", "--help"]))))

    def test_commands_exist(self):
        commands = set(re.search(r"\{([a-z,-]+)\}", help_text(["--help"])).group(1).split(","))
        used = set(re.findall(r'review\.py" ([a-z-]+)', body()))
        self.assertEqual(used, {"plan", "verify-prompt", "finish"})
        self.assertLessEqual(used, commands)

    def test_plugin_paths_exist(self):
        paths = re.findall(r"\$\{CLAUDE_PLUGIN_ROOT\}/([\w./-]*[\w-])", body())
        self.assertTrue(paths, "SKILL.md names no plugin path")
        for path in set(paths):
            with self.subTest(path=path):
                self.assertTrue((ROOT / path).is_file(), f"{path} is not a file in the repository")

    def test_results_explained(self):
        text = body()
        for result in ("`clean`", "`not_clean`", "`stopped`"):
            with self.subTest(result=result):
                self.assertIn(result, text)
        self.assertIn("commit a test that fails first, then the fix", text)

    def test_writing_rules(self):
        fields, text = split(SKILL)
        self.assertIsNone(BANNED.search(fields["description"] + text))


if __name__ == "__main__":
    unittest.main()
