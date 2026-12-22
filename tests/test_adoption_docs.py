"""Structural tests for the adoption steps of README.md."""

import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
README = (ROOT / "README.md").read_text(encoding="utf-8")


def section(text, heading, deepest=None):
    """Return the text under a Markdown heading, up to the next heading of the same or a higher level.

    With deepest set, the text also stops at any heading of that level or higher, so a parent
    heading's own text can be read without its subsections.
    """
    level = len(heading.split(" ", 1)[0])
    stop = max(level, deepest or level)
    found = re.search(rf"^{re.escape(heading)}\n(.*?)(?=^#{{1,{stop}}} |\Z)", text, re.S | re.M)
    if found is None:
        raise AssertionError(f"no heading {heading!r}")
    return found.group(1)


class AdoptionDocsTest(unittest.TestCase):
    def test_readme_names_only_existing_skills(self):
        named = set(re.findall(r"`/keel:([a-z-]+)`", README))
        self.assertTrue(named)
        self.assertIn("setup", named)
        commands = {path.parent.name for path in (ROOT / "skills").glob("*/SKILL.md")}
        self.assertEqual(named, commands)
        self.assertIn("Keel has seven commands", README)
        self.assertIn("## The seven commands", README)
        self.assertIn("run `/keel:setup`", section(README, "## Install", deepest=3))
        for name in named:
            with self.subTest(skill=name):
                self.assertTrue((ROOT / "skills" / name / "SKILL.md").is_file())

    def test_readme_install_points_at_callers(self):
        adoption = section(README, "### Adopting Keel in a project")
        self.assertIn("skills/pr-check", adoption)
        self.assertIn("skills/pr-check", section(README, "## Install", deepest=3))

    def test_readme_adoption_is_two_pull_requests(self):
        adoption = section(README, "### Adopting Keel in a project")
        first, second = adoption.index("Pull request 1"), adoption.index("Pull request 2")
        self.assertLess(first, second)
        for needle in (".claude/settings.json", ".claude/keel.toml", "`branches.grandfathered`", "rules files", "reviewed by hand"):
            self.assertIn(needle, adoption[first:second])
        for needle in ("skills/pr-check", "`keel-pr-check.yml`", "a required check"):
            self.assertIn(needle, adoption[second:])
        self.assertIn("reads `keel.toml` from the base", adoption)

    def test_readme_says_setup_drafts_the_first_pull_request(self):
        adoption = section(README, "### Adopting Keel in a project")
        first = adoption[adoption.index("Pull request 1"):adoption.index("Pull request 2")]
        for needle in ("`/keel:setup` drafts", "`project.owners`", "`paths.rules`", "`pull_requests.size`", "chore/keel-adopt", "on your word", "every other key"):
            with self.subTest(needle=needle):
                self.assertIn(needle, first)

    def test_readme_says_open_pull_requests_are_retitled(self):
        adoption = section(README, "### Adopting Keel in a project")
        self.assertIn("`branches.grandfathered` exempts the branch name only", adoption)
        self.assertIn("retitle", adoption)
        self.assertIn("one of Keel's fixed types", adoption)
        self.assertNotIn("commits.types", adoption)
        self.assertIn("`feat: add import`", adoption)

    def test_readme_says_open_pull_requests_are_updated_first(self):
        adoption = section(README, "### Adopting Keel in a project")
        for needle in (
            "update its branch with the default branch",
            "the base commit GitHub records for it predates `keel.toml`",
            "update the branch with its base branch",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, adoption)

    def test_readme_starts_open_pull_requests_at_round_1(self):
        adoption = section(README, "### Adopting Keel in a project")
        for needle in (
            "gets a Keel round 1 that reviews the whole change",
            "do not count toward Keel's round number",
            "is split or redesigned before any Keel round",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, adoption)

    def test_readme_names_the_pull_request_target_policy_step(self):
        adoption = section(README, "## Install", deepest=3)
        for needle in (
            "In a public repository, allow `pull_request_target` for `.github/workflows/keel-pr-check.yml` only",
            "Settings, Actions, Policies",
            "POST repos/<owner>/<repo>/actions/policies",
            '"allowed_events": ["pull_request_target"]',
            '"Administration" set to write',
            "A private or internal repository needs nothing",
            "runs no pull request code",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, adoption)
        caller = (ROOT / "skills" / "pr-check" / "keel-pr-check.yml").read_text(encoding="utf-8")
        self.assertIn("allow pull_request_target for this file only", caller)

    def test_readme_updating_keel_is_the_upgrade_flow(self):
        updating = section(README, "## Updating Keel")
        for needle in (
            "`/keel:upgrade`",
            "one chore ticket and one pull request",
            "rules change",
            "installs nothing",
            "`/reload-plugins`",
            "never moves a project or a machine to an older Keel commit",
            "`v0.1.0`",
            'claude plugin marketplace add "quiet-node/keel#<v0.2.0-sha>" --scope project',
            "claude plugin update keel@keel --scope project",
            "bumps `version` in `.claude-plugin/plugin.json`",
            "tags `v<version>` at that commit",
            "ships `shared/migrations.json`",
            "read as data only",
            "no code of the release runs",
            "`rename_key`, `remove_key`, `add_default`, and `move_table`",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, updating)
        self.assertNotIn("change `ref` to the new full commit hash", updating)
        self.assertIn("A `FAIL` before the first `DONE` line changes nothing", updating)
        self.assertIn("names what is left", updating)
        for gone in ("keel_config.py migrate", "migration code", "with no token", "Any `FAIL` changes nothing"):
            with self.subTest(gone=gone):
                self.assertNotIn(gone, updating)

    def test_readme_updating_keel_describes_the_session_start_notice(self):
        updating = section(README, "## Updating Keel")
        for needle in (
            "`This project uses Keel <pin>. Run /keel:upgrade.`",
            "`Keel <tag> is out. Run /keel:upgrade.`",
            "`This project's two Keel pins differ. Run /keel:upgrade.`",
            "at most one line",
            "2 seconds",
            "24 hours",
            "silent on any failure to look up or check",
            "a cache that cannot be written does not silence the line",
            "temporary git object database under the system temporary folder, removed before it exits",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, updating)
        self.assertNotRegex(updating, r"on any failure(?! to look up)")

    def test_readme_says_a_proof_that_cannot_run_keeps_a_problem_open(self):
        for needle in (
            "`❌ Still open` when it did or when its proof cannot run at the head, which adds `(needs a hand check: <reason>)` to the row",
            "when its proof cannot run, a reply that gives the reason in place of a proof and leaves the check to the owner",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, README)

    def test_readme_has_no_unsettled_markers(self):
        self.assertNotIn("CHECK", README)
        self.assertNotRegex(README, r"(?<!`)TODO(?!`)")
        self.assertNotRegex(README, "[\u2013\u2014]")

    def test_no_tracked_file_names_another_project(self):
        import subprocess

        other = "bag" + "ang"
        found = subprocess.run(["git", "grep", "-l", "-i", other], cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(found.stdout, "")
        self.assertEqual(found.returncode, 1, found.stderr)

    def test_readme_review_rules_state_the_fixed_policy(self):
        review = section(README, "## Review rules")
        for needle in (
            "Correctness",
            "Security",
            "Tests",
            "Rules-weakening",
            "Keel asks for Opus for the verifier and Security, and for Sonnet for the other reviewers.",
            "Session settings can change which model runs",
            "a line comment shows the model that each agent reported",
            "A non-blocking one that the pull request causes is listed in the summary only",
            "A defect that predates the pull request, blocking or not, is not posted: "
            "it is shown only in the session that ran the round.",
            "Only a provably wrong finding counts",
            "Rounds 1 and 2 review the whole pull request.",
            "Rounds 3, 4, and 5 review only the fixes since the previous round.",
            "The loop stops at the first clean round.",
            "A round 5 or later that is not clean ends `stopped`: the lead asks the owner",
            "A blocking defect gets a failing test before its fix",
            "| B1 | yes | Wrong behavior a user or a caller can reach: wrong output, a crash, a wrong exit code, a lost error |",
            "| B2 | yes | A security weakness |",
            "| B3 | yes | Data loss, data corruption, or a state that cannot be undone |",
            "| B4 | yes | An acceptance criterion not met, or not proven by a test, or a code fix of a posted defect that no test proves |",
            "| B5 | yes | A break of a rule in `CLAUDE.md` or `AGENTS.md`, or a check weakened without the ticket asking for it |",
            "| B6 | yes | User-facing text that says something false about what the program does |",
            "| N1 | no | A typo, or wording that is not false about what the program does |",
            "| N2 | no | A comment or docstring that is imprecise or contradicts the code, and that no user or caller relies on |",
            "| N3 | no | An unused variable or import, dead code, or wrong behavior that no user or caller can reach |",
            "| N4 | no | A missing test for behavior that existed before the pull request, or for behavior that no acceptance criterion names |",
            "| N5 | no | Process only, such as the order of the commits or the words of the pull request description |",
            "is not posted and does not block a clean result.",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, review)

    def test_readme_settings_fixes_the_automatic_rounds(self):
        self.assertIn("the five review rounds that run with no word from the owner", section(README, "## Settings"))

    def test_readme_review_rules_state_the_shared_check(self):
        review = section(README, "## Review rules")
        for needle in (
            "**Check.**",
            "once per round, at the head commit",
            "read from the default branch, never from the pull request",
            "with no shell",
            "No reviewer and no verifier builds the project or runs the whole suite again",
            "With no `[review]` table",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, review)

    def test_readme_settings_names_every_schema_key(self):
        settings = section(README, "## Settings")
        schema = json.loads((ROOT / "shared" / "keel.schema.json").read_text(encoding="utf-8"))

        def keys(node, prefix=""):
            for name, child in node.get("properties", {}).items():
                if "properties" in child:
                    yield from keys(child, f"{prefix}{name}.")
                else:
                    yield prefix + name

        found = list(keys(schema))
        self.assertTrue(found)
        for key in found:
            with self.subTest(key=key):
                self.assertIn(f"`{key}`", settings)


if __name__ == "__main__":
    unittest.main()
