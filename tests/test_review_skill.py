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
PROMPTS = ROOT / "skills" / "review"
PROMPT_FILES = sorted(path for path in PROMPTS.glob("*.md") if path.name != "SKILL.md")
sys.path.insert(0, str(ROOT / "skills" / "review"))

import review_panel  # noqa: E402
import round_comment  # noqa: E402

STEPS_IN_ORDER = (
    "keel.toml",
    "review_panel.py",
    "`model` set explicitly to that seat's `model` in the plan, never a fork and never an inherited model",
    "When the plan holds `security_review`",
    "`subagent_type: general-purpose`, `model: opus`, never a fork",
    "with `model: opus` and the prompt `${CLAUDE_PLUGIN_ROOT}/skills/review/verifier.md`, never a fork",
    'round_comment.py" finish',
    "Post the comment.",
    'round_comment.py" render',
    "gh pr comment",
)

BANNED = re.compile(r"[–—]|blocker|should.fix|bagang|ADR-|money", re.I)


def body():
    """Return the body of SKILL.md, without its frontmatter."""
    return split(SKILL)[1]


def help_text(module, argv):
    """Return what module.main prints for argv, such as ["--help"]."""
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.suppress(SystemExit):
        module.main(argv)
    return out.getvalue()


def command_blocks(text, script):
    """Return the fenced code blocks of text that run script."""
    return [block for block in re.findall(r"```[^\n]*\n(.*?)```", text, re.S) if script in block]


def step(text, number):
    """Return the text of numbered step `number` of SKILL.md."""
    found = re.search(rf"^{number}\. .*?(?=^{number + 1}\. |\Z)", text, re.S | re.M)
    return found.group(0)


class SkillTest(unittest.TestCase):
    def test_steps_present(self):
        fields, text = split(SKILL)
        self.assertEqual(fields["name"], "review")
        self.assertTrue(fields["description"])
        last = -1
        for needle in STEPS_IN_ORDER:
            with self.subTest(step=needle):
                position = text.find(needle, last + 1)
                self.assertGreater(position, last, f"{needle!r} missing or out of order")
                last = position

    def test_checkout_at_the_head(self):
        self.assertIn(
            "make the checkout at the head, `<dir>`: `git worktree add --detach <tmp>/head <head>`", body()
        )

    def test_config_comes_from_the_default_branch(self):
        text = body()
        self.assertIn("git show origin/<default>:.claude/keel.toml > <tmp>/keel.toml", text)
        self.assertIn("`git rev-parse --abbrev-ref HEAD` must print `<default>`", text)
        self.assertIn("`git rev-parse HEAD` must equal `git rev-parse origin/<default>`", text)
        self.assertIn("`git status --porcelain` must print nothing", text)
        (block,) = command_blocks(text, "review_panel.py")
        self.assertIn("--config <tmp>/keel.toml", block)

    def test_lead_reads_no_pull_request_text(self):
        text = body()
        self.assertIn("`gh api user --jq .login` must print a login in `project.owners`", text)
        self.assertIn("Take the ticket number alone, without reading the body", text)
        reads = [command for command in re.findall(r"`(gh pr view [^`]*)`", text) if re.search(r"--json \S*\bbody\b", command)]
        self.assertEqual(len(reads), 1)
        self.assertIn("--jq '.body | capture(", reads[0])

    def test_allowed_tools_only_read(self):
        fields, _ = split(SKILL)
        self.assertEqual(
            fields["allowed-tools"].split(", "),
            [
                "Bash(mktemp -d)",
                "Bash(git status --porcelain)",
                "Bash(git rev-parse *)",
                "Bash(git cat-file -t *)",
                "Bash(gh repo view --json nameWithOwner,defaultBranchRef)",
                "Bash(gh api user --jq .login)",
                "Read",
                "Agent",
            ],
        )
        self.assertIn("The skill pre-approves only commands that read and can neither write a file nor run code.", body())
        self.assertIn("never use `--edit-last` or `--delete-last`", body())

    def test_paths_are_nul_separated(self):
        text = body()
        self.assertIn("`git -c core.quotePath=false diff -z --no-renames --name-only --output=<tmp>/paths.txt <base>...<head>`", text)
        self.assertNotIn("the panel refuses a non-empty file with no NUL", text)

    def test_no_round_cap_exit(self):
        text = body()
        self.assertNotIn("Exit 3", text)
        self.assertNotIn("round cap is reached", text)
        self.assertIn("from round 2 on", step(text, 3))
        for path in [SKILL, *PROMPT_FILES]:
            with self.subTest(path=path.name):
                self.assertNotRegex(path.read_text(encoding="utf-8"), r"(?i)rounds 2 and 3")

    def test_no_round_after_split_or_redesign(self):
        text = body()
        self.assertIn(
            "`split_or_redesign`: an owned defect is still open at or after the round cap. Run no further round on this pull request: it is split or redesigned.",
            text,
        )

    def test_never_loads_what_it_reviews(self):
        text = body()
        self.assertIn("Never let a reviewer or the verifier load a skill, agent, or prompt under review.", text)
        self.assertIn(
            "The session runs from a checkout of the default branch, never from `<dir>`",
            text,
        )
        self.assertIn("git show <head>:<path>", text)
        self.assertIn("git diff --output=", text)
        self.assertIn("It never invokes the `/security-review` skill itself", text)
        self.assertIn("Its prompt is `${CLAUDE_PLUGIN_ROOT}/skills/review/security.md`", step(text, 6))

    def test_security_step_uses_its_prompt_file(self):
        security = step(body(), 6)
        self.assertIn("Its prompt is `${CLAUDE_PLUGIN_ROOT}/skills/review/security.md`", security)
        self.assertIn("It never invokes the `/security-review` skill itself", security)
        self.assertIn("`model: opus`, never a fork", security)
        shared = re.compile(r"<!-- shared reviewer rules: start -->.*?<!-- shared reviewer rules: end -->", re.S)
        prompt = (PROMPTS / "security.md").read_text(encoding="utf-8")
        self.assertEqual(shared.findall(prompt), shared.findall((PROMPTS / "correctness.md").read_text(encoding="utf-8")))
        self.assertEqual(len(shared.findall(prompt)), 1)

    def test_every_seat_must_answer(self):
        text = body()
        self.assertIn("start it again once, fresh, with the same model. If it fails again, stop the round", text)
        self.assertIn("Never count a failed seat as a seat with no claims.", text)
        self.assertIn("The security agent must answer like every planned seat", step(text, 6))
        self.assertIn("start it again once with `model: opus`; if it fails again, stop the round", step(text, 6))
        self.assertIn("A test-only commit, a merge, or a default-branch commit fixes no claim", step(text, 3))
        self.assertIn("the security agent whenever the plan holds `security_review`", text)
        self.assertIn("`agents` has one entry for every agent started this round", text)

    def test_verifier_gets_every_claim(self):
        text = body()
        verifier = step(text, 7)
        for phrase in (
            "every claim of every reviewer and of the security step, whatever grade",
            "numbered R<round>-C1, R<round>-C2",
            "every claim the last round left unsettled, with its old id: an owned defect still confirmed, a claim "
            "graded open, a claim waiting on an owner choice, a confirmed defect that predates the pull request with "
            "no ticket, and a claim whose fix has result `fail`",
            "Take them only from the round comment that `review_panel.py` counted",
            "`Decision <id>:` or `Ticket <id>: #<number>`",
            "a claim whose fix has result `fail`, carried with that failed fix commit",
            "a comment by `<author>` whose first line is `Contest <id>:`",
            "Only the first contest of each claim id counts",
        ):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, verifier)
        self.assertIn("Never pass one reviewer's output to another.", text)

    def test_lead_never_judges_a_claim(self):
        record = step(body(), 8)
        self.assertIn("its `claims` must hold every id you sent in `{claims}`, once each", record)
        self.assertIn(
            "every carried claim with `owned_by_pr` true that it refutes at the head must have a `fixes` entry naming that claim",
            record,
        )
        self.assertIn("has `model_id` `requested: <model>`, the model you started it with", record)
        self.assertIn("If something is still missing, stop the round and tell the owner.", record)
        self.assertIn("check its answer as in the first paragraph of this step, then use it whole", record)
        self.assertIn("Never edit a verdict, a refutation, a contest, or a fix", record)
        self.assertIn("`round_cap` (`review.round_cap` from `<tmp>/keel.toml`, or 3 when absent)", record)

    def test_owner_learns_the_comment_forms(self):
        result = step(body(), 10)
        for form in ("`Contest <id>:`", "`Decision <id>:`", "`Ticket <id>: #<number>`"):
            with self.subTest(form=form):
                self.assertIn(form, result)

    def test_every_prompt_field_has_its_fill(self):
        text = body()
        fields = set()
        for prompt in PROMPT_FILES:
            fields |= set(re.findall(r"\{([a-z_]+)\}", prompt.read_text(encoding="utf-8")))
        self.assertTrue(fields)
        for field in sorted(fields):
            with self.subTest(field=field):
                self.assertRegex(text, rf"(?m)^   - `\{{{field}\}}`: \S")

    def test_plugin_paths_exist(self):
        paths = re.findall(r"\$\{CLAUDE_PLUGIN_ROOT\}/([\w./-]*[\w-])", body())
        self.assertTrue(paths, "SKILL.md names no plugin path")
        for path in set(paths):
            with self.subTest(path=path):
                self.assertTrue((ROOT / path).is_file(), f"{path} is not a file in the repository")

    def test_round_comment_commands_exist(self):
        blocks = command_blocks(body(), "round_comment.py")
        self.assertEqual(len(blocks), 2)
        commands = set(re.search(r"\{([a-z,]+)\}", help_text(round_comment, ["--help"])).group(1).split(","))
        used = [re.search(r'round_comment\.py" (\S+)', block).group(1) for block in blocks]
        self.assertEqual(used, ["finish", "render"])
        self.assertLessEqual(set(used), commands)
        self.assertIn("--out <record>", blocks[0])

    def test_panel_flags_exist(self):
        (block,) = command_blocks(body(), "review_panel.py")
        used = set(re.findall(r"--[a-z][a-z-]*", block))
        accepted = set(re.findall(r"--[a-z][a-z-]*", help_text(review_panel, ["--help"])))
        self.assertEqual(used, {"--config", "--paths-file", "--ticket-file", "--security", "--comments-file"})
        self.assertLessEqual(used, accepted)

    def test_writing_rules(self):
        fields, text = split(SKILL)
        self.assertIsNone(BANNED.search(fields["description"] + text))


if __name__ == "__main__":
    unittest.main()
