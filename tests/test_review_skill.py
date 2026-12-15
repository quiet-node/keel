"""Structural tests for skills/review/SKILL.md: the steps of /keel:review, in order, and its record-only mode.

These pin the rules the skill states; the replay of ticket #11 measures whether an agent follows them.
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
PROMPTS = ROOT / "prompts"
sys.path.insert(0, str(ROOT / "scripts"))

import review_panel  # noqa: E402
import review_ready  # noqa: E402
import round_comment  # noqa: E402

STEPS_IN_ORDER = (
    "keel.toml",
    "review_panel.py",
    "`model` set explicitly to that seat's `model` in the plan, never a fork and never an inherited model",
    "When the plan holds `security_review`",
    "`subagent_type: general-purpose`, `model: opus`, never a fork",
    "with `model: opus` and the prompt `${CLAUDE_PLUGIN_ROOT}/prompts/verifier.md`, never a fork",
    'round_comment.py" finish',
    "Post the comment, in lead mode only",
    'round_comment.py" comment',
    "gh pr comment",
    'round_comment.py" mechanical',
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

    def test_record_only_mode_documented(self):
        text = body()
        for line in (
            "- Lead mode: it prints nothing.",
            "- Record-only mode: it prints a path.",
            "Record-only mode: `<base>` is `KEEL_REPLAY_BASE` and `<head>` is `KEEL_REPLAY_HEAD`.",
            "and the ticket is the file at `KEEL_REPLAY_TICKET`.",
            "The session runs in a clean checkout of the base, the trusted rules, never of the head: "
            "`git rev-parse HEAD` must equal `KEEL_REPLAY_BASE`",
            "make the checkout at the head, `<dir>`, in both modes: `git worktree add --detach <tmp>/head <head>`",
            "in record-only mode `not_run`: one entry `{\"seat\": \"<seat>\", \"step\": \"code-review\", "
            "\"reason\": \"record-only\"}`",
            "The config is the file at `KEEL_REPLAY_CONFIG` when that variable is set",
            "**The record-only rule: the skill writes the validated record to `KEEL_REPLAY_OUT`, posts nothing, "
            "and calls no GitHub write command.**",
            "`<record>` is the path `KEEL_REPLAY_OUT` holds in record-only mode",
            "- `{n}`: the pull request number. In record-only mode: `none`.",
            "In record-only mode, add this line to every prompt, the verifier's included: `This round has no pull "
            "request: {n} is none. Skip every gh command in this prompt, read the ticket from the file {ticket}, "
            "and treat the pull request body as empty.`",
        ):
            with self.subTest(line=line):
                self.assertIn(line, text)

    def test_config_comes_from_the_default_branch(self):
        text = body()
        self.assertIn("git show origin/<default>:.claude/keel.toml > <tmp>/keel.toml", text)
        self.assertIn("Otherwise run `git show <base>:.claude/keel.toml > <tmp>/keel.toml`.", text)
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
        self.assertIn("--jq '.body | (capture(", reads[0])

    def test_allowed_tools_only_read(self):
        fields, _ = split(SKILL)
        self.assertEqual(
            fields["allowed-tools"].split(", "),
            [
                "Bash(printenv KEEL_REPLAY_OUT)",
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

    def test_paths_are_nul_separated_and_harness_checked(self):
        text = body()
        self.assertIn("`git -c core.quotePath=false diff -z --no-renames --name-only --output=<tmp>/paths.txt <base>...<head>`", text)
        self.assertIn("run it in the session's checkout, never in the head's", text)
        self.assertIn("The panel takes the check's verdict, not path matching", text)
        self.assertNotIn("the panel refuses a non-empty file with no NUL", text)
        (block,) = command_blocks(text, "review_panel.py")
        self.assertIn("--harness-paths-file <tmp>/harness.txt --harness-exit <harness exit code>", block)
        self.assertIn("note its exit code: 0, 1, and 2 are its answers, so pass each to the panel", text)

    def test_no_round_cap_exit(self):
        text = body()
        self.assertNotIn("Exit 3", text)
        self.assertNotIn("round cap is reached", text)
        self.assertIn("from round 2 on", step(text, 3))
        for path in [SKILL, *sorted(PROMPTS.glob("*.md"))]:
            with self.subTest(path=path.name):
                self.assertNotRegex(path.read_text(encoding="utf-8"), r"(?i)rounds 2 and 3")

    def test_no_round_after_split_or_redesign(self):
        text = body()
        self.assertIn(
            "`split_or_redesign`: an owned defect is still open at or after the round cap. Run no further round on this pull request: it is split or redesigned.",
            text,
        )

    def test_spec_rounds_have_no_cap(self):
        spec = (ROOT / "SPEC.md").read_text(encoding="utf-8")
        self.assertIn("- Round 2 and every later round read the fix commits in full", spec)
        self.assertNotRegex(spec, r"(?i)rounds 2 and 3")

    def test_never_loads_what_it_reviews(self):
        text = body()
        self.assertIn("Never let a reviewer or the verifier load a skill, agent, or prompt under review.", text)
        self.assertIn(
            "The session runs from a checkout of the default branch in lead mode and of the base in record-only mode, "
            "never from `<dir>`",
            text,
        )
        self.assertIn("git show <head>:<path>", text)
        self.assertIn("git diff --output=", text)
        self.assertIn("It never invokes the `/security-review` skill itself", text)
        self.assertIn("Its prompt is `${CLAUDE_PLUGIN_ROOT}/prompts/security.md`", step(text, 6))

    def test_security_step_uses_its_prompt_file(self):
        security = step(body(), 6)
        self.assertIn("Its prompt is `${CLAUDE_PLUGIN_ROOT}/prompts/security.md`", security)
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
        for prompt in PROMPTS.glob("*.md"):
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
        self.assertEqual(len(blocks), 3)
        commands = set(re.search(r"\{([a-z,]+)\}", help_text(round_comment, ["--help"])).group(1).split(","))
        used = [re.search(r'round_comment\.py" (\S+)', block).group(1) for block in blocks]
        self.assertEqual(used, ["finish", "comment", "mechanical"])
        self.assertLessEqual(set(used), commands)
        self.assertIn("--out <record>", blocks[0])

    def test_posts_parts_then_main(self):
        post = step(body(), 9)
        (block,) = command_blocks(post, "round_comment.py")
        self.assertIn("--report <tmp>/reports/1.md --report <tmp>/reports/2.md", block)
        self.assertIn("--out-dir <tmp>/comment", block)
        for phrase in (
            "Post nothing to the pull request until every agent of the round has finished.",
            "post each part file first, in the order printed, with `gh pr comment <n> --repo <repo> --body-file <part>`",
            "run the same command again with one `--part-url <url>` for each part, in the same order",
            "Post `<tmp>/comment/main.md` last",
        ):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, post)
        self.assertLess(post.find("post each part file first"), post.find("Post `<tmp>/comment/main.md` last"))

    def test_records_effort(self):
        text = body()
        self.assertIn("its `effort`, the effort set in its Agent call, or `default` when the call set none", step(text, 8))
        self.assertIn("Save each agent's whole answer, as returned, to `<tmp>/reports/<i>.md`", text)
        self.assertIn("An agent that returned nothing gets a report file holding the line `No report: the agent returned nothing.`", text)
        self.assertIn("`base_ref` as `<baseRefName>` in lead mode", step(text, 8))

    def test_lead_checks_the_gate_after_posting(self):
        post = step(body(), 9)
        for phrase in (
            "gh api \"repos/<repo>/commits/<head>/statuses?per_page=100\" --jq '[.[] | select(.context == \"keel/review\")][0].state'",
            "If the round is not clean and it prints `success`",
            "gh run rerun <id>",
        ):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, post)

    def test_mechanical_round_step(self):
        mechanical = step(body(), 11)
        for phrase in (
            "only merges the default branch into a head that has a clean round",
            'round_comment.py" mechanical --head <new head> --from <clean head>',
            "The `keel/review` check verifies the merge itself",
        ):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, mechanical)

    def test_panel_flags_exist(self):
        (block,) = command_blocks(body(), "review_panel.py")
        used = set(re.findall(r"--[a-z][a-z-]*", block))
        accepted = set(re.findall(r"--[a-z][a-z-]*", help_text(review_panel, ["--help"])))
        self.assertEqual(
            used, {"--config", "--paths-file", "--ticket-file", "--security", "--comments-file", "--harness-paths-file",
             "--harness-exit"}
        )
        self.assertLessEqual(used, accepted)

    def test_record_only_lists_every_code_review_seat(self):
        record = step(body(), 8)
        self.assertIn(
            "for each planned seat whose prompt has the code-review step: every seat but the breaker and the verifier.",
            record,
        )
        self.assertNotIn("`correctness` and `reader`", record)

    def test_spec_every_lens_seat_runs_code_review(self):
        spec = (ROOT / "SPEC.md").read_text(encoding="utf-8")
        rules = spec[spec.index("### 6.1 Rules") : spec.index("### 6.2 Models")]
        self.assertIn(
            "- Every lens seat (records, gate weakening, correctness, tests and simplicity, invariants lens, and "
            "the reader) runs `/code-review high <n>` as its first step. Its findings are candidates the verifier "
            "runs, nothing more. The breaker, the security step, and the verifier do not run it. [CTO 2026-12-15]",
            rules,
        )
        self.assertIn(
            "- The reviewer that runs `/code-review high` also checks for loops nested over all rows and for reads "
            "of a whole table.",
            rules,
        )
        self.assertIn("- So every lens seat carries this checklist. [CTO 2026-12-15]", rules)
        self.assertNotIn("the correctness reviewer carries this checklist", rules)

    def test_readiness_runs_before_any_agent(self):
        text = body()
        self.assertIn(
            "--jq '.body | (capture(\"(?:Closes|Part of) #(?<t>[0-9]+)\") | .t) as $t | if test(\"\\\\b(close[sd]?|fix(e[sd])?"
            "|resolve[sd]?) #\" + $t + \"\\\\b\"; \"i\") then \"Closes \" + $t else \"Part of \" + $t end'",
            text,
        )
        self.assertIn("A body that says `Part of #<t>` and also closes #<t> with any GitHub closing keyword", text)
        (block,) = command_blocks(text, "review_ready.py")
        used = set(re.findall(r"--[a-z][a-z-]*", block))
        accepted = set(re.findall(r"--[a-z][a-z-]*", help_text(review_ready, ["--help"])))
        self.assertEqual(
            used,
            {"--config", "--check-runs-file", "--ticket", "--link", "--labels-file", "--comments-file", "--commits-file"},
        )
        self.assertLessEqual(used, accepted)
        self.assertLess(text.index("review_ready.py"), text.index("review_panel.py"))
        for line in (
            "`gh api -X GET repos/<repo>/commits/<head>/check-runs -f check_name=<check> -f filter=latest > <tmp>/check-runs.json`",
            "`git rev-list --topo-order --parents <base>..<head> > <tmp>/commits.txt`",
            "Exit 1 or 2: show its message to the owner and stop. No agent starts.",
            "Record-only mode skips this check: it has no pull request and no CI.",
            "When it prints a `trial` that is not null, copy it into the draft as `trial`.",
        ):
            with self.subTest(line=line):
                self.assertIn(line, text)

    def test_spec_states_readiness(self):
        spec = (ROOT / "SPEC.md").read_text(encoding="utf-8")
        rules = spec[spec.index("### 6.1 Rules") : spec.index("### 6.2 Models")]
        for phrase in (
            "**Before a round starts** [CTO 2026-12-15]",
            "the check named by `review.required_check` is green at the head",
            "an owner comment whose first line is `Trial <hash>:` confirms a trial of a commit of the pull request",
            "Without `review.required_check`, `/keel:review` stops in lead mode",
            "- the commit the owner tried, and every commit after it, when the ticket needs a trial;",
        ):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, rules)
        config = spec[spec.index("### 8.1") : spec.index("## 9.")]
        self.assertIn("required CI check", config)
        self.assertIn('required_check = "required"', config)

    def test_writing_rules(self):
        fields, text = split(SKILL)
        self.assertIsNone(BANNED.search(fields["description"] + text))


if __name__ == "__main__":
    unittest.main()
