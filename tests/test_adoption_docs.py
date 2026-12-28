"""Structural tests for README.md and the pages under docs/."""

import json
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "skills" / "review"))

import review  # noqa: E402

README = (ROOT / "README.md").read_text(encoding="utf-8")
DOCS = {path.stem: path.read_text(encoding="utf-8") for path in sorted((ROOT / "docs").glob("*.md"))}
MANUAL = "\n".join([README, *DOCS.values()])


def section(text, heading):
    """Return the text under a Markdown heading, up to the next heading of the same or a higher level."""
    level = len(heading.split(" ", 1)[0])
    found = re.search(rf"^{re.escape(heading)}\n(.*?)(?=^#{{1,{level}}} |\Z)", text, re.S | re.M)
    if found is None:
        raise AssertionError(f"no heading {heading!r}")
    return found.group(1)


def prose(text):
    """Return Markdown text without its fenced code blocks."""
    return re.sub(r"^ *(`{3,})[^\n]*\n.*?^ *\1$", "", text, flags=re.S | re.M)


def anchors(text):
    """Return the anchors GitHub gives the headings of Markdown text."""
    titles = re.findall(r"^#{1,6} (.+)$", prose(text), re.M)
    return {re.sub(r"[^\w\- ]", "", title.lower()).replace(" ", "-") for title in titles}


class FrontPageTest(unittest.TestCase):
    def test_readme_is_short(self):
        self.assertLessEqual(len(README.split()), 1100)

    def test_readme_has_the_standard_sections(self):
        self.assertEqual(
            re.findall(r"^## (.+)$", prose(README), re.M),
            ["Why Keel", "Review: every finding needs proof", "Commands", "Install", "How it works", "Configuration", "Documentation", "Updating Keel", "Development", "License"],
        )

    def test_readme_names_each_reviewer_with_its_model(self):
        rows = re.findall(r"^\| (Correctness|Security|Tests|Rules) \| (\w+) \|", section(README, "## Review: every finding needs proof"), re.M)
        seats = {"Correctness": "correctness", "Security": "security", "Tests": "tests", "Rules": review.RULES_SEAT}
        self.assertEqual({seats[name]: model.lower() for name, model in rows} | {"verifier": "opus"}, review.MODELS)
        self.assertIn("It runs on Opus", section(README, "## Review: every finding needs proof"))
        self.assertEqual(review.AUTO_ROUNDS, 5)

    def test_readme_gives_the_two_install_commands(self):
        install = section(README, "## Install")
        self.assertIn('claude plugin marketplace add "quiet-node/keel#<keel-sha>" --scope project', install)
        self.assertIn("claude plugin install keel@keel --scope project", install)

    def test_readme_answers_the_pointer_in_the_caller(self):
        caller = (ROOT / "skills" / "pr-check" / "keel-pr-check.yml").read_text(encoding="utf-8")
        self.assertIn("allow pull_request_target for this file only (Settings, Actions, Policies), or the run ends in startup_failure: see the README", caller)
        install = section(README, "## Install")
        self.assertIn("`startup_failure`", install)
        self.assertIn("[allow `pull_request_target`](docs/setup.md#set-up-by-hand)", install)
        self.assertIn("pull_request_target", section(DOCS["setup"], "### Set up by hand"))

    def test_every_shipped_pointer_to_the_readme_has_a_test(self):
        """Each pointer listed here is checked against the text it promises by a test of this class."""
        pointers = {
            "skills/pr-check/keel-pr-check.yml": "see the README",
            "skills/setup/SKILL.md": "as the two install commands write it (README, Install)",
            "skills/setup/setup.py": "the two install commands in the README write it",
            "skills/upgrade/upgrade.py": 'by hand (README "Updating Keel")',
        }
        found = {}
        for folder in ("hooks", "shared", "skills"):
            for path in sorted((ROOT / folder).rglob("*")):
                if path.suffix in {".json", ".md", ".py", ".toml", ".yml"}:
                    lines = [line for line in path.read_text(encoding="utf-8").splitlines() if "README" in line]
                    if lines:
                        found[path.relative_to(ROOT).as_posix()] = lines
        self.assertEqual(sorted(found), sorted(pointers))
        for name, pointer in pointers.items():
            with self.subTest(file=name):
                self.assertEqual(len(found[name]), 1)
                self.assertIn(pointer, found[name][0])

    def test_readme_answers_the_pointer_in_the_upgrade_message(self):
        self.assertIn("[Updating Keel](docs/setup.md#updating-keel) covers the details and updating by hand", section(README, "## Updating Keel"))
        updating = section(DOCS["setup"], "## Updating Keel")
        self.assertIn("install the release by hand with the two commands below at its full commit hash, type `/reload-plugins`, and run `/keel:upgrade`", updating)
        self.assertRegex(updating, r'claude plugin marketplace add "quiet-node/keel#<[^>]+>" --scope project\n *claude plugin update keel@keel --scope project')

    def test_readme_links_every_page(self):
        listed = re.findall(r"^- \[[^]]+\]\(docs/([a-z]+)\.md\)", section(README, "## Documentation"), re.M)
        self.assertEqual(sorted(listed), ["commands", "review", "rules", "settings", "setup"])
        self.assertEqual(sorted(listed), sorted(DOCS))

    def test_every_relative_link_resolves(self):
        for page in (ROOT / "README.md", *sorted((ROOT / "docs").glob("*.md"))):
            links = re.findall(r"\]\(((?!https?://|<)[^)\s]+)\)", prose(page.read_text(encoding="utf-8")))
            for link in links:
                with self.subTest(page=page.name, link=link):
                    name, _, anchor = link.partition("#")
                    target = page.parent / name if name else page
                    self.assertTrue(target.is_file())
                    if anchor:
                        self.assertIn(anchor, anchors(target.read_text(encoding="utf-8")))


class AdoptionDocsTest(unittest.TestCase):
    def test_readme_names_only_existing_skills(self):
        table = section(README, "## Commands")
        named = set(re.findall(r"^\| `/keel:([a-z-]+)` \|", table, re.M))
        self.assertTrue(named)
        self.assertIn("setup", named)
        commands = {path.parent.name for path in (ROOT / "skills").glob("*/SKILL.md")}
        self.assertEqual(named, commands)
        self.assertEqual(set(re.findall(r"`/keel:([a-z-]+)`", MANUAL)), commands)
        self.assertEqual(set(re.findall(r"^## `/keel:([a-z-]+)`$", DOCS["commands"], re.M)), commands)
        self.assertIn("Keel has seven commands", table)
        self.assertIn("run `/keel:setup`", section(README, "## Install"))
        self.assertIn("Run `/keel:setup`", section(DOCS["setup"], "## Install"))
        for name in named:
            with self.subTest(skill=name):
                self.assertTrue((ROOT / "skills" / name / "SKILL.md").is_file())

    def test_readme_install_points_at_callers(self):
        adoption = section(DOCS["setup"], "## Adopting Keel in a project")
        self.assertIn("skills/pr-check", adoption)
        self.assertIn("skills/pr-check", section(DOCS["setup"], "## Install"))

    def test_readme_adoption_is_two_pull_requests(self):
        adoption = section(DOCS["setup"], "## Adopting Keel in a project")
        first, second = adoption.index("Pull request 1"), adoption.index("Pull request 2")
        self.assertLess(first, second)
        for needle in (".claude/settings.json", ".claude/keel.toml", "`branches.grandfathered`", "rules files", "reviewed by hand"):
            self.assertIn(needle, adoption[first:second])
        for needle in ("skills/pr-check", "`keel-pr-check.yml`", "a required check"):
            self.assertIn(needle, adoption[second:])
        self.assertIn("reads `keel.toml` from the base", adoption)

    def test_readme_says_setup_drafts_the_first_pull_request(self):
        adoption = section(DOCS["setup"], "## Adopting Keel in a project")
        first = adoption[adoption.index("Pull request 1"):adoption.index("Pull request 2")]
        for needle in ("`/keel:setup` drafts", "`project.owners`", "`paths.rules`", "`pull_requests.size`", "chore/keel-adopt", "on your word", "every other key"):
            with self.subTest(needle=needle):
                self.assertIn(needle, first)

    def test_readme_says_open_pull_requests_are_retitled(self):
        adoption = section(DOCS["setup"], "## Adopting Keel in a project")
        self.assertIn("`branches.grandfathered` exempts the branch name only", adoption)
        self.assertIn("retitle", adoption)
        self.assertIn("one of Keel's fixed types", adoption)
        self.assertNotIn("commits.types", adoption)
        self.assertIn("`feat: add import`", adoption)

    def test_readme_says_open_pull_requests_are_updated_first(self):
        adoption = section(DOCS["setup"], "## Adopting Keel in a project")
        for needle in (
            "update its branch with the default branch",
            "the base commit GitHub records for it predates `keel.toml`",
            "update the branch with its base branch",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, adoption)

    def test_readme_starts_open_pull_requests_at_round_1(self):
        adoption = section(DOCS["setup"], "## Adopting Keel in a project")
        for needle in (
            "gets a Keel round 1 that reviews the whole change",
            "do not count toward Keel's round number",
            "is split or redesigned before any Keel round",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, adoption)

    def test_readme_names_the_pull_request_target_policy_step(self):
        adoption = section(DOCS["setup"], "## Install")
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
        updating = section(DOCS["setup"], "## Updating Keel")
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
        updating = section(DOCS["setup"], "## Updating Keel")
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
                self.assertIn(needle, DOCS["review"])

    def test_readme_has_no_unsettled_markers(self):
        self.assertNotIn("CHECK", MANUAL)
        self.assertNotRegex(MANUAL, r"(?<!`)TODO(?!`)")
        self.assertNotRegex(MANUAL, "[\u2013\u2014]")

    def test_no_tracked_file_names_another_project(self):
        import subprocess

        other = "bag" + "ang"
        found = subprocess.run(["git", "grep", "-l", "-i", other], cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(found.stdout, "")
        self.assertEqual(found.returncode, 1, found.stderr)

    def test_readme_review_rules_state_the_fixed_policy(self):
        review = DOCS["review"]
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
        self.assertIn("the five review rounds that run with no word from the owner", DOCS["settings"])

    def test_readme_review_rules_state_the_shared_check(self):
        review = DOCS["review"]
        for needle in (
            "\n## Check\n",
            "once per round, at the head commit",
            "read from the default branch, never from the pull request",
            "with no shell",
            "No reviewer and no verifier builds the project or runs the whole suite again",
            "With no `[review]` table",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, review)

    def test_readme_settings_names_every_schema_key(self):
        settings = DOCS["settings"]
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
