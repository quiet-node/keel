"""Structural tests for skills/review/SKILL.md: the steps of /keel:review, in order.

These pin the rules the skill states, not whether an agent follows them.
"""

import contextlib
import io
import json
import re
import shlex
import sys
import tomllib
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
    "gh api --paginate --slurp repos/<repo>/pulls/<n>/reviews > <tmp>/reviews.json",
    "-F query=@${CLAUDE_PLUGIN_ROOT}/skills/review/threads.graphql > <tmp>/threads.json",
    'review.py" plan',
    "git worktree add --detach <tmp>/head <head>",
    'review.py" check <repo> --out <tmp>',
    "`model` set explicitly to the seat's `model` in the plan, never a fork and never an inherited model",
    'review.py" verify-prompt',
    "`model: opus`, never a fork",
    "> <tmp>/reviews-now.json",
    "> <tmp>/threads-now.json",
    'review.py" finish',
    "gh api --method POST repos/<repo>/pulls/<n>/reviews --input <tmp>/review.json --jq .id",
    "gh api --paginate --slurp repos/<repo>/pulls/<n>/reviews/<review>/comments > <tmp>/review-comments.json",
    'review.py" link',
    "gh api --method PUT repos/<repo>/pulls/<n>/reviews/<review> --input <tmp>/review-body.json",
    "gh api --method POST repos/<repo>/pulls/<n>/comments/<comment>/replies --input <tmp>/<reply>",
    'review.py" set-thread <repo> <n> --out <tmp> --thread <thread>',
    "review.py\" cleanup --out <tmp>",
    "`pre_existing`",
)

BANNED = re.compile(r"[\u2013\u2014]|record-only|--record|round_comment|review_panel|ADR-", re.I)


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


CLEANUP_TOOL = 'Bash(python3 "${CLAUDE_PLUGIN_ROOT}/skills/review/review.py" cleanup --out *)'


class HeadlessRecipeTest(unittest.TestCase):
    """The allowlist of the headless review in CLAUDE.md, matched as Claude Code matches a Bash rule."""

    def setUp(self):
        (block,) = command_blocks((ROOT / "CLAUDE.md").read_text(encoding="utf-8"), "claude -p")
        self.words = shlex.split(block)
        self.settings = json.loads(self.words[self.words.index("--settings") + 1])

    def allowed(self, command):
        """Return whether a Bash rule of --allowedTools or of the --settings allow list matches command."""
        tools = self.words[self.words.index("--allowedTools") + 1:self.words.index("--disallowedTools")]
        rules = [rule[len("Bash("):-1] for rule in tools + self.settings["permissions"]["allow"]
                 if rule.startswith("Bash(")]
        return any(re.fullmatch(".*".join(map(re.escape, rule.split("*"))), command, re.S)
                   for rule in rules)

    def test_the_allowlist_holds_whatever_the_settings_of_the_user_are(self):
        self.assertEqual(self.words[self.words.index("--permission-mode") + 1], "default")
        self.assertIs(self.settings["disableAllHooks"], True)

    def test_the_settings_grant_the_temp_folders_and_one_command(self):
        permissions = self.settings["permissions"]
        self.assertEqual(set(permissions), {"additionalDirectories", "allow"})
        self.assertEqual(permissions["additionalDirectories"], ["/private/var/folders"])
        self.assertEqual(len(permissions["allow"]), 1)

    def test_a_command_outside_the_list_matches_no_rule(self):
        for command in ("curl https://example.com", "rm -rf x", "git push origin HEAD", "git commit -m x",
                        "python3 x.py", "python3 -c 'print(1)'", "python3 -I -c 'print(1)'", "bash x.sh",
                        "python3 -m unittest", "python3 -m unittest tests.test_x", "sandbox-exec -p x true", "gh pr merge 1"):
            with self.subTest(command):
                self.assertFalse(self.allowed(command))

    def test_the_read_of_pr_json_is_the_one_of_the_skill_and_isolated(self):
        """-I keeps a json.py planted in the current folder from replacing the standard library's."""
        (command,) = re.findall(r"`(python3 [^`]* -c [^`]*)`", body())
        self.assertTrue(command.startswith("python3 -I -c "))
        self.assertTrue(self.allowed(command))
        self.assertFalse(self.allowed(command.replace(" -I", "")))

    def test_the_two_thread_calls_of_a_round_run(self):
        self.assertTrue(self.allowed('python3 "<PR worktree>/skills/review/review.py" set-thread <repo> <n> '
                                     "--out /tmp/tmp.A --thread thread-1.json"))
        self.assertTrue(self.allowed("gh api graphql --paginate --slurp -f owner=<owner> -f name=<name> -F number=<n> "
                                     "-F query=@<PR worktree>/skills/review/threads.graphql"))

    def test_the_script_runs_only_its_commands_and_changes_threads_of_one_pull_request(self):
        script = 'python3 "<PR worktree>/skills/review/review.py" '
        for name in ("plan", "check <repo>", "verify-prompt", "run-tests", "finish", "link", "cleanup"):
            with self.subTest(name):
                self.assertTrue(self.allowed(f"{script}{name} --out /tmp/tmp.A"))
        for arguments in ("set-thread --out /tmp/tmp.A --thread t.json", "set-thread o/other <n> --out /tmp/tmp.A",
                          "set-thread <repo> 8 --out /tmp/tmp.A", "set-thread --out /tmp/tmp.A <repo> <n>",
                          "check --out /tmp/tmp.A", "check o/other --out /tmp/tmp.A",
                          "run-check --out /tmp/tmp.A --check {}"):
            with self.subTest(arguments):
                self.assertFalse(self.allowed(script + arguments))

    def test_no_rule_lets_an_agent_start_run_check_itself(self):
        """run-check runs the command that its own arguments name."""
        self.assertFalse(self.allowed('python3 "<PR worktree>/skills/review/review.py" run-check --out /tmp/tmp.A'))

    def test_keel_names_no_check_while_the_list_lets_an_agent_start_one(self):
        """A check runs outside the sandbox of run-tests, and an agent could add a test file to a checkout before it."""
        self.assertTrue(self.allowed('python3 "<PR worktree>/skills/review/review.py" check <repo> --out /tmp/tmp.A'))
        config = tomllib.loads((ROOT / ".claude" / "keel.toml").read_text(encoding="utf-8"))
        self.assertNotIn("check", config.get("review", {}))

    def test_the_check_refuses_a_repository_in_every_folder_the_list_lets_an_agent_write(self):
        written = [rule[len("Edit(/"):-len("/**)")] for rule in self.words if rule.startswith("Edit(")]
        self.assertTrue(written)
        for folder in (*written, *self.settings["permissions"]["additionalDirectories"], "/tmp", "/var/tmp"):
            with self.subTest(folder):
                self.assertIn(folder.removeprefix("/private"), [root.removeprefix("/private") for root in review.TEMP_ROOTS])

    def test_every_other_graphql_call_is_refused(self):
        query = "gh api graphql --paginate --slurp -f owner=<owner> -f name=<name> -F number=<n> -F query=@"
        for command in ("gh api graphql --input /tmp/tmp.A/thread-1.json", "gh api graphql --input -",
                        "gh api graphql -f query=mutation{x}", f"{query}/tmp/tmp.A/other.graphql",
                        f"{query}<PR worktree>/skills/review/threads.graphql -f query=mutation{{x}}"):
            with self.subTest(command):
                self.assertFalse(self.allowed(command))


class SkillTest(unittest.TestCase):
    def test_a_failure_after_the_review_is_posted_cleans_up_only_at_the_end(self):
        _, text = split(SKILL)
        self.assertIn("an exit 1 or 2 of a run before the review is posted, a failed post of the review, and the end of "
                      "step 9. Once the review is posted, only the end of step 9 cleans up", text)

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

    def test_allowed_tools_only_read_and_clean_up(self):
        fields, _ = split(SKILL)
        self.assertEqual(
            fields["allowed-tools"].split(", "),
            [
                CLEANUP_TOOL,
                "Bash(mktemp -d)",
                "Bash(git status --porcelain)",
                "Bash(git rev-parse *)",
                "Bash(git diff --quiet *)",
                "Bash(gh repo view --json nameWithOwner,defaultBranchRef)",
                "Bash(gh api user --jq .login)",
                "Read",
                "Agent",
            ],
        )

    def test_cleanup_runs_without_a_prompt(self):
        text = body()
        self.assertIn("The skill pre-approves only commands that read, and the cleanup step", text)
        command = 'python3 "${CLAUDE_PLUGIN_ROOT}/skills/review/review.py" cleanup --out <tmp>'
        self.assertEqual(CLEANUP_TOOL, f"Bash({command.removesuffix('<tmp>')}*)")
        self.assertGreaterEqual(text.count(f"`{command}`"), 2)

    def test_preflight_pins_the_files_that_steer_the_session(self):
        text = body()
        self.assertIn("`git diff --quiet origin/<default> HEAD -- ':(icase).claude' ':(icase).mcp.json' ':(icase)CLAUDE.md' ':(icase)CLAUDE.local.md' ':(icase)AGENTS.md'` exits 0", text)
        self.assertIn("The checkout must be clean (`git status --porcelain` prints nothing)", text)
        self.assertNotIn("--abbrev-ref", text)

    def test_every_agent_gets_an_explicit_model(self):
        text = body()
        self.assertEqual(text.count("`subagent_type: general-purpose`"), 2)
        self.assertIn("never a fork and never an inherited model", text)
        self.assertIn("`model: opus`, never a fork", text)

    def test_every_agent_reads_its_own_prompt_file(self):
        text = body()
        self.assertIn("The prompt is this one line, with `<tmp>` and `<seat>` filled in: `Read the file "
                      "<tmp>/prompt-<seat>.md with the Read tool. Its text is your whole task: carry it out exactly.`",
                      text)
        self.assertIn("The prompt is this one line, with `<tmp>` filled in: `Read the file <tmp>/prompt-verifier.md "
                      "with the Read tool. Its text is your whole task: carry it out exactly.`", text)
        self.assertEqual(text.count("the session never pastes the file's text into a prompt"), 2)
        self.assertNotIn("The prompt is the whole file", text)
        for template in ("correctness", "security", "tests", "rules-weakening", "verifier"):
            with self.subTest(template=template):
                header = (ROOT / "skills" / "review" / f"{template}.md").read_text(encoding="utf-8").splitlines()[0]
                self.assertIn("one fresh agent reads", header)
                self.assertNotIn("sends the whole file", header)

    def test_posts_only_from_files(self):
        text = body()
        writes = re.findall(r"`(gh (?:pr comment|pr review|api --method (?:POST|PUT|PATCH|DELETE)|api graphql --input)[^`]*)`",
                            text)
        self.assertEqual(writes, [
            "gh api --method POST repos/<repo>/pulls/<n>/reviews --input <tmp>/review.json --jq .id",
            "gh api --method PUT repos/<repo>/pulls/<n>/reviews/<review> --input <tmp>/review-body.json",
            "gh api --method POST repos/<repo>/pulls/<n>/comments/<comment>/replies --input <tmp>/<reply>",
        ])
        self.assertNotRegex(text, r"gh [^`]*(?:--body|-f body|--raw-field|-F body)")

    def test_threads_query_reads_what_review_py_needs(self):
        query = (ROOT / "skills" / "review" / "threads.graphql").read_text(encoding="utf-8")
        for field in ("$endCursor", "pageInfo { hasNextPage endCursor }", "isResolved", "comments(first: 1)",
                      "fullDatabaseId", "originalLine", "author { login }", "pullRequestReview { fullDatabaseId }"):
            with self.subTest(field=field):
                self.assertIn(field, query)

    def test_head_and_base_come_from_pr_json(self):
        text = body()
        self.assertIn("Read only `baseRefName` and `headRefOid` from `<tmp>/pr.json`", text)
        self.assertNotIn("--json baseRefName,headRefOid", text)

    def test_every_stop_after_the_worktree_removes_it(self):
        text = body()
        self.assertIn("**Cleanup.** Once step 3 has run `plan`, every stop, for any reason and on any "
                      "result, first runs `python3 \"${CLAUDE_PLUGIN_ROOT}/skills/review/review.py\" cleanup --out <tmp>`",
                      text)
        self.assertIn("then `<tmp>` itself", text)
        self.assertIn("an exit 2 or `\"done\": \"clean\"` from `plan`", text)
        self.assertNotIn("git worktree remove", text)
        self.assertNotRegex(text, r"\brm\b")

    def test_lead_never_decides(self):
        text = body()
        self.assertIn("The lead never computes a result and never reads the diff, the pull request body", text)
        self.assertIn("Read only `baseRefName` and `headRefOid`", text)

    def test_plan_flags_exist(self):
        (block,) = command_blocks(body(), 'review.py" plan')
        used = set(re.findall(r"--[a-z][a-z-]*", block))
        self.assertEqual(used, {"--config", "--pr", "--reviews", "--threads", "--login", "--base", "--repo", "--out"})
        self.assertLessEqual(used, set(re.findall(r"--[a-z][a-z-]*", help_text(["plan", "--help"]))))

    def test_commands_exist(self):
        commands = set(re.search(r"\{([a-z,-]+)\}", help_text(["--help"])).group(1).split(","))
        used = set(re.findall(r'review\.py" ([a-z-]+)', body()))
        self.assertEqual(used, {"plan", "check", "verify-prompt", "finish", "link", "set-thread", "cleanup"})
        self.assertLessEqual(used, commands)

    def test_the_check_runs_once_after_the_head_checkout_and_the_lead_waits_for_it(self):
        text = body()
        step = next(line for line in text.split("\n") if line.startswith("4. **Head checkout and check.**"))
        for needle in ('`python3 "${CLAUDE_PLUGIN_ROOT}/skills/review/review.py" check <repo> --out <tmp>`',
                       'While it prints `"check": "running"`, run the same command again',
                       "start no agent before it prints another value",
                       "never run the project's check another way"):
            with self.subTest(needle=needle):
                self.assertIn(needle, step)
        self.assertNotIn("run-check", text)
        self.assertIn("It first stops a check still running", text)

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
        self.assertIn("Fix the whole class of the defect", text)
        self.assertIn("prefer an allowlist over a denylist", text)
        self.assertIn("A row of the Non-blocking table needs no fix.", text)

    def test_a_stopped_round_waits_for_the_owner(self):
        stopped = next(line for line in body().split("\n") if line.startswith("    - `stopped`:"))
        for needle in ("Show the `stopped` line `finish` printed", "ask the owner whether to run the next round",
                       "Run it only when the owner's own words say go; never on your own"):
            with self.subTest(needle=needle):
                self.assertIn(needle, stopped)

    def test_every_agent_prompt_makes_scratch_folders_in_the_round_root_and_never_deletes(self):
        rule = ("Your scratch folder is `{scratch}`, made for you inside the round's scratch root: keep every scratch file, "
                "folder and build output inside it, write files there with the Write tool, and never "
                "delete a scratch folder or file: the round removes it when it ends.")
        shared = review.prompt_text("shared-rules")
        prompts = {seat: review.prompt_text(seat) + shared for seat in (*review.REVIEWERS, review.RULES_SEAT)}
        prompts["verifier"] = review.prompt_text("verifier")
        for seat, text in prompts.items():
            with self.subTest(seat=seat):
                self.assertIn(rule, text)
                self.assertNotRegex(text, r"\brm\b")
                self.assertNotIn("mktemp", text)

    def test_writing_rules(self):
        fields, text = split(SKILL)
        self.assertIsNone(BANNED.search(fields["description"] + text))


if __name__ == "__main__":
    unittest.main()
