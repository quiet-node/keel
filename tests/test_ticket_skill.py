"""Structural tests for skills/ticket/SKILL.md: the steps of /keel:ticket, in order."""

import re
import sys
import unittest
from pathlib import Path

from .frontmatter import split

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "shared"))

from check_commit_title import TYPES  # noqa: E402

SKILL = Path(__file__).resolve().parents[1] / "skills" / "ticket" / "SKILL.md"

STEPS_IN_ORDER = (
    "ticket_sections.py",
    "check_layout.py",
    "--body-file",
    "model: sonnet",
    "skills/ticket/checker.md",
    "gh issue create",
)


class SkillTest(unittest.TestCase):
    def test_steps_present(self):
        fields, body = split(SKILL)
        self.assertEqual(fields["name"], "ticket")
        self.assertTrue(fields["description"])
        last = -1
        for needle in STEPS_IN_ORDER:
            with self.subTest(step=needle):
                position = body.find(needle, last + 1)
                self.assertGreater(position, last, f"{needle!r} missing or out of order")
                last = position

    def test_allowed_tools_are_pinned_to_the_steps(self):
        fields, _ = split(SKILL)
        names = [f"type: {kind}" for kind in TYPES] + [f"size: {size}" for size in "SML"]
        labels = ", ".join(f'Bash(gh label create "{name}")' for name in names)
        self.assertEqual(
            fields["allowed-tools"],
            f"Bash(python3 *check_layout.py* *), {labels}, Bash(gh issue create *), Read, Write, Agent",
        )

    def test_at_most_three_passes(self):
        _, body = split(SKILL)
        step4 = re.search(r"^4\. .*?(?=^5\. )", body, re.S | re.M).group(0)
        self.assertIn("at most 3 checker passes", step4)
        self.assertIn("When the third pass still answers `REWRITE`, start no fourth pass", step4)
        self.assertIn("files it as is or asks for a rewrite", step4)

    def test_no_config_and_no_recheck_protocol(self):
        fields, body = split(SKILL)
        for needle in ("--config", "keel.toml", "diff -u", "OWNER", "previous answer"):
            with self.subTest(needle=needle):
                self.assertNotIn(needle, body + fields["allowed-tools"])

    def test_checker_gets_the_body_and_the_section_table_paths_only(self):
        _, body = split(SKILL)
        step3 = re.search(r"^3\. .*?(?=^4\. )", body, re.S | re.M).group(0)
        self.assertIn("subagent_type: Explore", step3)
        self.assertIn(
            "followed by the path BODY and the path `${CLAUDE_PLUGIN_ROOT}/shared/ticket_sections.py`, and nothing else",
            step3,
        )
        self.assertIn("You are given two paths", (SKILL.parent / "checker.md").read_text(encoding="utf-8"))
        self.assertNotIn("CLAUDE_PROJECT_DIR", step3)

    def test_exit_2_names_every_cause(self):
        _, body = split(SKILL)
        step2 = re.search(r"^2\. .*?(?=^3\. )", body, re.S | re.M).group(0)
        for cause in ("usage error", "could not be read", "longer than 65536 characters"):
            with self.subTest(cause=cause):
                self.assertIn(cause, step2)

    def test_title_is_proposed_with_the_body(self):
        _, body = split(SKILL)
        step4 = re.search(r"^4\. .*?(?=^5\. )", body, re.S | re.M).group(0)
        self.assertIn("a short title in plain words from the draft's problem", step4)
        self.assertIn("no Conventional type prefix (`fix:`, `feat:`) and no scope", step4)
        self.assertIn("Show the title, the two labels and the body together", step4)
        self.assertIn("Never ask the owner to write a title", step4)

    def test_filing_approval_covers_the_shown_title(self):
        _, body = split(SKILL)
        step5 = re.search(r"^5\. .*", body, re.S | re.M).group(0)
        self.assertIn("That approval covers the title and labels shown: ask no second question", step5)
        self.assertIn("asks for a different title, rewrite TITLE", step5)
        self.assertNotIn("in the owner's words", step5)

    def test_filing_creates_both_labels_and_files_with_them(self):
        _, body = split(SKILL)
        step5 = re.search(r"^5\. .*", body, re.S | re.M).group(0)
        last = -1
        for command in (
            'gh label create "type: TYPE"',
            'gh label create "size: SIZE"',
            "Never pass `--force`",
            'gh issue create --title "TITLE" --body-file BODY --label "type: TYPE" --label "size: SIZE"',
        ):
            with self.subTest(command=command):
                position = step5.find(command, last + 1)
                self.assertGreater(position, last, f"{command!r} missing or out of order")
                last = position
        self.assertEqual(body.count("--force"), 1)

    def test_title_is_safe_in_the_shell_command(self):
        _, body = split(SKILL)
        step4 = re.search(r"^4\. .*?(?=^5\. )", body, re.S | re.M).group(0)
        step5 = re.search(r"^5\. .*", body, re.S | re.M).group(0)
        self.assertIn(
            "TITLE is one line and holds only letters, digits, spaces, and the characters `. , : ( ) / _ -`", step4
        )
        self.assertIn('gh issue create --title "TITLE" --body-file BODY', step5)
        self.assertIn("rewrite TITLE by the same rules of step 4 and show it again", step5)

    def test_commands_page_example_proposes_a_plain_title(self):
        page = (SKILL.parents[2] / "docs" / "commands.md").read_text(encoding="utf-8")
        self.assertIn('proposes the plain title "Export notes to CSV"', page)

    def test_filing_waits_for_the_owner(self):
        _, body = split(SKILL)
        self.assertRegex(body, r"(?i)only when the owner asks")


if __name__ == "__main__":
    unittest.main()
