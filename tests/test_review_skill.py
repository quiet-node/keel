"""Structural tests for skills/review/SKILL.md: the steps of /keel:review, in order, and its record-only mode."""

import contextlib
import io
import re
import sys
import unittest
from pathlib import Path

from .frontmatter import split

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "skills" / "review" / "SKILL.md"
sys.path.insert(0, str(ROOT / "scripts"))

import review_panel  # noqa: E402
import round_comment  # noqa: E402

PROMPTS = ROOT / "prompts"

STEPS_IN_ORDER = (
    "keel.toml",
    "review_panel.py",
    "`model` set explicitly to that seat's `model` in the plan, never a fork and never an inherited model",
    "When the plan holds `security_review`",
    "prompts/verifier.md",
    "round_comment.py\" finish",
    "Post the comment, in lead mode only",
    "round_comment.py\" render",
    "gh pr comment",
)


def help_text(module, argv):
    """Return what module.main prints for argv, such as ["--help"]."""
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.suppress(SystemExit):
        module.main(argv)
    return out.getvalue()


def panel_flags():
    """Return every --flag the parser of review_panel.py accepts, from its help text."""
    return set(re.findall(r"--[a-z][a-z-]*", help_text(review_panel, ["--help"])))


def command_blocks(body, script):
    """Return the fenced code blocks of body that run script."""
    return [block for block in re.findall(r"```[^\n]*\n(.*?)```", body, re.S) if script in block]


class SkillTest(unittest.TestCase):
    def test_steps_present(self):
        fields, body = split(SKILL)
        self.assertEqual(fields["name"], "review")
        self.assertTrue(fields["description"])
        last = -1
        for needle in STEPS_IN_ORDER:
            with self.subTest(step=needle):
                position = body.find(needle, last + 1)
                self.assertGreater(position, last, f"{needle!r} missing or out of order")
                last = position

    def test_record_only_mode_documented(self):
        _, body = split(SKILL)
        for needle in ("KEEL_REPLAY_OUT", "KEEL_REPLAY_BASE", "KEEL_REPLAY_HEAD", "KEEL_REPLAY_TICKET"):
            with self.subTest(variable=needle):
                self.assertIn(needle, body)
        self.assertRegex(body, r"(?i)posts nothing")
        self.assertRegex(body, r"(?i)calls no GitHub write command")
        self.assertIn("`<record>` is the path `KEEL_REPLAY_OUT` holds in record-only mode", body)
        self.assertIn("In record-only mode, add this line to every prompt, the verifier's included", body)

    def test_config_comes_from_the_default_branch(self):
        _, body = split(SKILL)
        self.assertIn("git show origin/<default>:.claude/keel.toml > <tmp>/keel.toml", body)
        self.assertIn("`git rev-parse --abbrev-ref HEAD` must print `<default>`", body)
        (block,) = command_blocks(body, "review_panel.py")
        self.assertIn("--config <tmp>/keel.toml", block)

    def test_allowed_tools_hold_no_github_write_but_the_comment(self):
        fields, _ = split(SKILL)
        tools = [tool.strip() for tool in fields["allowed-tools"].split(", ")]
        self.assertNotIn("Bash(gh *)", tools)
        self.assertNotIn("Bash(git *)", tools)
        gh = {tool for tool in tools if tool.startswith("Bash(gh ")}
        self.assertEqual(gh, {"Bash(gh repo view *)", "Bash(gh pr view *)", "Bash(gh issue view *)", "Bash(gh pr comment *)"})
        self.assertFalse([tool for tool in tools if "push" in tool])

    def test_every_seat_and_claim_is_accounted_for(self):
        _, body = split(SKILL)
        self.assertIn("Never count a failed seat as a seat with no claims.", body)
        self.assertIn("its `claims` must hold every id you sent in `{claims}`, once each", body)
        self.assertIn("`agents` has one entry for each planned seat", body)
        self.assertIn("Never edit a verdict, a refutation, a contest, or a fix", body)

    def test_every_prompt_field_has_its_fill(self):
        _, body = split(SKILL)
        fields = set()
        for prompt in PROMPTS.glob("*.md"):
            fields |= set(re.findall(r"\{([a-z_]+)\}", prompt.read_text(encoding="utf-8")))
        self.assertTrue(fields)
        for field in sorted(fields):
            with self.subTest(field=field):
                self.assertIn(f"`{{{field}}}`", body)

    def test_never_loads_what_it_reviews(self):
        _, body = split(SKILL)
        self.assertRegex(body, r"(?i)never let a reviewer or the verifier load a skill, agent, or prompt")
        self.assertRegex(body, r"(?i)checkout of the default branch")
        self.assertIn("git show <head>:<path>", body)
        self.assertIn("git diff --output=", body)

    def test_verifier_gets_every_claim(self):
        _, body = split(SKILL)
        self.assertRegex(body, r"(?i)every claim of every reviewer")
        self.assertRegex(body, r"(?i)whatever grade")
        self.assertIn("C1, C2", body)
        self.assertRegex(body, r"(?i)with its old id")
        self.assertRegex(body, r"(?i)every contest")
        self.assertRegex(body, r"(?i)never pass one reviewer's output to another")

    def test_plugin_paths_exist(self):
        _, body = split(SKILL)
        paths = re.findall(r"\$\{CLAUDE_PLUGIN_ROOT\}/([\w./-]*[\w-])", body)
        self.assertTrue(paths, "SKILL.md names no plugin path")
        for path in set(paths):
            with self.subTest(path=path):
                self.assertTrue((ROOT / path).is_file(), f"{path} is not a file in the repository")

    def test_round_comment_commands_exist(self):
        _, body = split(SKILL)
        blocks = command_blocks(body, "round_comment.py")
        self.assertEqual(len(blocks), 2)
        commands = set(re.search(r"\{([a-z,]+)\}", help_text(round_comment, ["--help"])).group(1).split(","))
        used = [re.search(r'round_comment\.py" (\S+)', block).group(1) for block in blocks]
        self.assertEqual(used, ["finish", "render"])
        self.assertLessEqual(set(used), commands)
        self.assertIn("--out <record>", blocks[0])

    def test_panel_flags_exist(self):
        _, body = split(SKILL)
        blocks = command_blocks(body, "review_panel.py")
        self.assertTrue(blocks, "no command block runs review_panel.py")
        used = set().union(*(re.findall(r"--[a-z][a-z-]*", block) for block in blocks))
        accepted = panel_flags()
        self.assertTrue({"--config", "--paths-file"} <= accepted)
        self.assertTrue({"--config", "--paths-file"} <= used)
        self.assertLessEqual(used, accepted)


if __name__ == "__main__":
    unittest.main()
