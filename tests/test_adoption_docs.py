"""Structural tests for the adoption steps of README.md."""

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
        self.assertNotIn("setup", named)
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

    def test_readme_says_open_pull_requests_are_retitled(self):
        adoption = section(README, "### Adopting Keel in a project")
        self.assertIn("`branches.grandfathered` exempts the branch name only", adoption)
        self.assertIn("retitle", adoption)
        self.assertIn("one of Keel's fixed types", adoption)
        self.assertNotIn("commits.types", adoption)
        self.assertIn("`feat: add import`", adoption)

    def test_readme_starts_open_pull_requests_at_round_1(self):
        adoption = section(README, "### Adopting Keel in a project")
        for needle in (
            "gets a Keel round 1 that reviews the whole change",
            "do not count toward Keel's round number",
            "is split or redesigned before any Keel round",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, adoption)


if __name__ == "__main__":
    unittest.main()
