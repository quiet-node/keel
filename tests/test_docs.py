"""Checks that README.md and SPEC.md describe the keel/review gate a project installs."""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def section(text, heading):
    """Return the text of the Markdown section that starts at heading, up to the next heading of its level or above."""
    level = len(heading) - len(heading.lstrip("#"))
    start = text.index(heading + "\n")
    following = re.compile(rf"^#{{1,{level}}} ", re.M)
    end = following.search(text, start + len(heading) + 1)
    return text[start : end.start() if end else len(text)]


class GateDocsTest(unittest.TestCase):
    def test_readme_install_steps(self):
        install = section((ROOT / "README.md").read_text(encoding="utf-8"), "## Install")
        for phrase in (
            "examples/callers/keel-review-gate.yml",
            ".github/workflows/keel-review-gate.yml",
            "`keel/review`",
            "GitHub Actions",
            "Require status checks to pass",
        ):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, install)

    def test_spec_describes_the_gate(self):
        spec = (ROOT / "SPEC.md").read_text(encoding="utf-8")
        rules = section(spec, "### 6.1 Rules that apply now, whatever the panel")
        for phrase in ("<!-- keel-review-record", "<details>", "<!-- keel-review-mechanical head:", "`keel/review`"):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, rules)
        delivery = section(spec, "## 9. Delivery and pinning")
        for phrase in ("review-gate.yml", "`keel/review`", "pull_request_target", "issue_comment"):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, delivery)


if __name__ == "__main__":
    unittest.main()
