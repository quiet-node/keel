"""Checks that README.md and SPEC.md describe the keel/review gate a project installs."""

import json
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

    def test_readme_rule_adds_the_check_next_to_existing_ones(self):
        install = section((ROOT / "README.md").read_text(encoding="utf-8"), "## Install")
        self.assertIn("never replace", install)
        blocks = re.findall(r"```json\n(.*?)```", install, re.S)
        rules = [json.loads(block) for block in blocks if "required_status_checks" in block]
        self.assertEqual(len(rules), 1)
        checks = rules[0]["parameters"]["required_status_checks"]
        self.assertIn({"context": "keel/review", "integration_id": 15368}, checks)
        self.assertGreater(len(checks), 1)

    def test_spec_states_the_gate_limits_plainly(self):
        delivery = section((ROOT / "SPEC.md").read_text(encoding="utf-8"), "## 9. Delivery and pinning")
        for phrase in (
            "stops mistakes and outsiders, not a session that holds the owner's token",
            "without a merge",
            "post a made-up clean round",
            "only network read before",
            "posts nothing",
            "fails closed",
            "a job named `keel/review`",
            "If the runner dies",
            "Known limit: a failed read of the pull request",
            "`github-actions[bot]`",
        ):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, delivery)
        self.assertNotIn("none cancelled", delivery)

    def test_readme_copies_the_gate_caller_once(self):
        install = section((ROOT / "README.md").read_text(encoding="utf-8"), "## Install")
        self.assertNotIn("Copy `examples/callers/keel-review-gate.yml`", install)
        self.assertEqual(install.count("Copy each workflow in `examples/callers`"), 1)

    def test_spec_binds_a_round_to_its_base(self):
        rules = section((ROOT / "SPEC.md").read_text(encoding="utf-8"), "### 6.1 Rules that apply now, whatever the panel")
        self.assertIn("`base_ref`", rules)
        self.assertIn("reviewed against", rules)

    def test_spec_recovery_from_a_tampered_comment_needs_a_new_round(self):
        rules = section((ROOT / "SPEC.md").read_text(encoding="utf-8"), "### 6.1 Rules that apply now, whatever the panel")
        self.assertIn("deleting it alone could bring back an earlier round", rules)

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
