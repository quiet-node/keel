"""Tests for scripts/check_pr.py: the ticket, branch, and title checks and where the config comes from."""

import ast
import contextlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
# Stand-in for modules of open pull requests; the real module in scripts/ wins once it exists.
sys.path.append(str(ROOT / "tests" / "stand_ins"))

import check_commit_title  # noqa: E402
import check_pr  # noqa: E402

TYPES = ["feat", "fix", "docs", "refactor", "chore", "test", "perf"]
CONFIG = {
    "project": {"owners": ["quiet-node"]},
    "commits": {"types": TYPES, "scopes": ["ops"]},
    "branches": {"grandfathered": ["harness/old-ci"]},
}
CONFIG_TOML = """\
version = 1

[project]
repo = "quiet-node/keel"
default_branch = "main"
owners = ["quiet-node"]

[commits]
types = ["feat", "fix", "docs", "refactor", "chore", "test", "perf"]
scopes = ["ops"]

[branches]
grandfathered = ["harness/old-ci"]
"""
GIT_ENV = {
    **os.environ,
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_SYSTEM": os.devnull,
    "GIT_AUTHOR_NAME": "Test",
    "GIT_AUTHOR_EMAIL": "test@example.com",
    "GIT_COMMITTER_NAME": "Test",
    "GIT_COMMITTER_EMAIL": "test@example.com",
}


def ticket(number=184, author="quiet-node"):
    """Return a ticket in the shape of the GitHub REST issues API."""
    return {"number": number, "user": {"login": author}}


def lines(title="fix: count once", body="Closes #184", branch="fix/184-undo-mark", issue=None, config=CONFIG):
    """Run every check in process and return the printed lines."""
    return check_pr.run_checks(title, body, branch, ticket() if issue is None else issue, config)


def git(repo, *args):
    """Run git in repo with the machine's git configuration ignored; return stdout."""
    result = subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True, check=True, env=GIT_ENV
    )
    return result.stdout.strip()


class TempDirCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)

    def write(self, name, text):
        """Write text to name in the temp dir and return the path as a string."""
        path = self.tmp / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return str(path)

    def repo_with_config(self, toml=CONFIG_TOML):
        """Make a directory holding .claude/keel.toml, as a checkout does; return its path."""
        self.write("repo/.claude/keel.toml", toml)
        return self.tmp / "repo"

    def run_main(self, *argv):
        """Run main in process; return (exit code, stdout, stderr)."""
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = check_pr.main(list(argv))
        return code, out.getvalue(), err.getvalue()


class TicketRefTest(unittest.TestCase):
    def test_one_reference_passes(self):
        self.assertIn("PASS ticket-ref", lines(body="Closes #184"))
        self.assertIn("PASS ticket-ref", lines(body="Part of #184"))

    def test_two_references_fail(self):
        result = lines(body="Closes #5 and Part of #6")
        self.assertIn("FAIL ticket-ref: found 2 ticket references", result)

    def test_no_reference_fails(self):
        result = lines(body="see #7")
        self.assertIn("FAIL ticket-ref: found 0 ticket references", result)

    def test_repeated_reference_fails(self):
        result = lines(body="Part of #5\n\nmore text\n\nPart of #5")
        self.assertIn("FAIL ticket-ref: found 2 ticket references", result)

    def test_non_owner_author_fails(self):
        result = lines(issue=ticket(author="stranger"))
        self.assertIn("FAIL ticket-ref: issue #184 is written by 'stranger', not an owner", result)

    def test_pull_request_is_not_a_ticket(self):
        issue = {**ticket(), "pull_request": {"url": "https://api.github.com/repos/quiet-node/keel/pulls/184"}}
        result = lines(issue=issue)
        self.assertIn("FAIL ticket-ref: #184 is a pull request, not a ticket", result)

    def test_owner_author_passes_ignoring_case(self):
        self.assertIn("PASS ticket-ref", lines(issue=ticket(author="Quiet-Node")))

    def test_ticket_of_another_number_fails(self):
        result = lines(issue=ticket(number=185))
        self.assertIn("FAIL ticket-ref: issue #184 could not be read", result)

    def test_unreadable_ticket_fails(self):
        for issue in ({}, {"message": "Not Found"}, {"number": 184}):
            with self.subTest(issue=issue):
                result = lines(issue=issue)
                self.assertIn("FAIL ticket-ref: issue #184 could not be read", result)

    def test_reference_is_case_insensitive_and_whole_word(self):
        self.assertIn("PASS ticket-ref", lines(body="closes #184"))
        self.assertIn("found 0 ticket references", lines(body="Closes #1844x")[0])
        self.assertIn("found 0 ticket references", lines(body="Disclosures #184")[0])


class BranchTest(unittest.TestCase):
    def test_matching_number_passes(self):
        self.assertIn("PASS branch", lines(branch="fix/184-undo-mark"))

    def test_number_differs_fails(self):
        result = lines(branch="fix/185-undo-mark")
        self.assertIn("FAIL branch: branch number 185 differs from ticket 184", result)

    def test_unknown_type_fails(self):
        result = lines(branch="bugfix/184-x")
        self.assertIn("FAIL branch: branch type 'bugfix' is not a commit type", result)

    def test_slug_with_capital_and_underscore_fails(self):
        result = lines(branch="fix/184-Undo_Mark")
        self.assertIn(
            "FAIL branch: branch slug 'Undo_Mark' is not lowercase letters, digits, and hyphens", result
        )

    def test_name_without_the_form_fails(self):
        for branch in ("main", "fix/undo-mark", "fix/184", "fix/184-"):
            with self.subTest(branch=branch):
                result = lines(branch=branch)
                self.assertIn(f"FAIL branch: branch '{branch}' is not <type>/<n>-<slug>", result)

    def test_slug_may_hold_any_run_of_lowercase_letters_digits_and_hyphens(self):
        for branch in ("fix/184-undo--mark", "fix/184-x-", "fix/184--x", "fix/184-0", "fix/184-a-1-b"):
            with self.subTest(branch=branch):
                self.assertIn("PASS branch", lines(branch=branch))

    def test_slug_with_slash_fails(self):
        result = lines(branch="fix/184-a/b")
        self.assertIn("FAIL branch: branch slug 'a/b' is not lowercase letters, digits, and hyphens", result)

    def test_grandfathered_branch_passes(self):
        self.assertIn("PASS branch", lines(branch="harness/old-ci", title="chore: tidy ci"))

    def test_all_problems_are_listed(self):
        result = lines(branch="bugfix/185-X")
        self.assertIn(
            "FAIL branch: branch type 'bugfix' is not a commit type; "
            "branch slug 'X' is not lowercase letters, digits, and hyphens; "
            "branch number 185 differs from ticket 184",
            result,
        )

    def test_number_not_compared_when_the_ticket_is_unknown(self):
        result = lines(body="Closes #1 and Closes #2", branch="fix/184-x")
        self.assertIn("PASS branch", result)
        self.assertIn("FAIL ticket-ref: found 2 ticket references", result)


class TitleCheckTest(unittest.TestCase):
    def test_title_matching_branch_prefix_passes(self):
        self.assertIn("PASS title", lines(title="fix: count once", branch="fix/184-x"))

    def test_scope_and_breaking_mark_keep_the_type(self):
        self.assertIn("PASS title", lines(title="fix(ops)!: count once", branch="fix/184-x"))

    def test_type_differing_from_branch_prefix_fails(self):
        result = lines(title="feat: x", branch="fix/184-x")
        self.assertIn("FAIL title: title type 'feat' differs from branch prefix 'fix'", result)

    def test_title_rejected_by_check_title_fails_with_its_message(self):
        with mock.patch.object(
            check_commit_title, "check_title", return_value=["title error: one", "title error: two"]
        ) as check:
            result = lines(title="fix: count once")
        self.assertIn("FAIL title: title error: one; title error: two", result)
        check.assert_called_once_with("fix: count once", TYPES, ["ops"], False)

    def test_rejected_title_reports_no_prefix_comparison(self):
        with mock.patch.object(check_commit_title, "check_title", return_value=["title error: one"]):
            result = lines(title="feat: x", branch="fix/184-x")
        self.assertIn("FAIL title: title error: one", result)

    def test_title_with_a_type_outside_the_list_fails(self):
        result = lines(title="bugfix: count once", branch="fix/184-x")
        self.assertTrue(any(line.startswith("FAIL title:") for line in result), result)

    def test_grandfathered_branch_skips_prefix_equality(self):
        self.assertIn("PASS title", lines(title="chore: tidy ci", branch="harness/old-ci"))

    def test_grandfathered_branch_still_checks_format_and_types(self):
        result = lines(title="harness: tidy ci", branch="harness/old-ci")
        self.assertTrue(any(line.startswith("FAIL title:") for line in result), result)
        result = lines(title="tidy ci", branch="harness/old-ci")
        self.assertTrue(any(line.startswith("FAIL title:") for line in result), result)

    def test_branch_without_a_prefix_skips_prefix_equality(self):
        result = lines(title="fix: count once", branch="main")
        self.assertIn("PASS title", result)
        self.assertTrue(any(line.startswith("FAIL branch:") for line in result), result)

    def test_reuses_commit_title_module(self):
        tree = ast.parse((ROOT / "scripts" / "check_pr.py").read_text(encoding="utf-8"))
        imported = {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
        self.assertIn("check_commit_title", imported)
        patterns = [value for value in vars(check_pr).values() if isinstance(value, re.Pattern)]
        for title in ("fix: count once", "feat(ops)!: x", "chore: y"):
            for pattern in patterns:
                with self.subTest(title=title, pattern=pattern.pattern):
                    self.assertIsNone(pattern.fullmatch(title))
        with mock.patch.object(check_commit_title, "check_title", return_value=["title error: sentinel"]):
            self.assertIn("FAIL title: title error: sentinel", lines())

    def test_title_functions_use_no_regular_expression_but_the_branch_one(self):
        tree = ast.parse((ROOT / "scripts" / "check_pr.py").read_text(encoding="utf-8"))
        functions = [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name in ("title_type", "title_problems")]
        self.assertEqual(len(functions), 2)
        for function in functions:
            names = {n.id for n in ast.walk(function) if isinstance(n, ast.Name)}
            with self.subTest(function=function.name):
                self.assertNotIn("re", names)
                self.assertFalse({"TICKET_REF", "SLUG"} & names)


class OutputTest(TempDirCase):
    def inputs(self, title="fix: count once", body="Closes #184", branch="fix/184-undo-mark", issue=None):
        """Write the three text inputs and the ticket; return the flags that name them."""
        return [
            "--title-file", self.write("title", title + "\n"),
            "--body-file", self.write("body", body),
            "--branch-file", self.write("branch", branch + "\n"),
            "--ticket-file", self.write("ticket.json", json.dumps(ticket() if issue is None else issue)),
        ]  # fmt: skip

    def test_every_check_prints_one_line_and_all_pass_exits_0(self):
        repo = self.repo_with_config()
        code, out, err = self.run_main("--repo-dir", str(repo), *self.inputs())
        self.assertEqual(
            (code, out, err), (0, "PASS ticket-ref\nPASS branch\nPASS title\n", "")
        )

    def test_all_checks_run_after_a_failure_and_exit_is_1(self):
        repo = self.repo_with_config()
        inputs = self.inputs(title="feat: x", body="Closes #5 and Part of #6", branch="bugfix/184-x")
        code, out, _ = self.run_main("--repo-dir", str(repo), *inputs)
        self.assertEqual(code, 1)
        self.assertEqual(
            out.splitlines(),
            [
                "FAIL ticket-ref: found 2 ticket references",
                "FAIL branch: branch type 'bugfix' is not a commit type",
                "FAIL title: title type 'feat' differs from branch prefix 'bugfix'",
            ],
        )

    def test_event_path_gives_title_body_and_branch(self):
        repo = self.repo_with_config()
        event = {"pull_request": {"title": "fix: count once", "body": "Closes #184", "head": {"ref": "fix/184-x"}}}
        flags = ["--event-path", self.write("event.json", json.dumps(event)),
                 "--ticket-file", self.write("ticket.json", json.dumps(ticket()))]  # fmt: skip
        code, out, _ = self.run_main("--repo-dir", str(repo), *flags)
        self.assertEqual((code, out), (0, "PASS ticket-ref\nPASS branch\nPASS title\n"))

    def test_event_with_no_body_counts_zero_references(self):
        repo = self.repo_with_config()
        event = {"pull_request": {"title": "fix: x", "body": None, "head": {"ref": "fix/184-x"}}}
        code, out, _ = self.run_main("--repo-dir", str(repo), "--event-path", self.write("e.json", json.dumps(event)))
        self.assertEqual(code, 1)
        self.assertIn("FAIL ticket-ref: found 0 ticket references", out)

    def test_ticket_file_is_not_needed_when_there_is_no_single_reference(self):
        repo = self.repo_with_config()
        inputs = self.inputs(body="no reference")[:6]
        code, out, _ = self.run_main("--repo-dir", str(repo), *inputs)
        self.assertEqual(code, 1)
        self.assertIn("FAIL ticket-ref: found 0 ticket references", out)

    def test_missing_ticket_file_fails_the_ticket_check(self):
        repo = self.repo_with_config()
        inputs = self.inputs()[:6]
        code, out, _ = self.run_main("--repo-dir", str(repo), *inputs)
        self.assertEqual(code, 1)
        self.assertIn("FAIL ticket-ref: issue #184 could not be read", out)

    def test_ticket_number_flag_prints_the_single_reference(self):
        code, out, _ = self.run_main("--ticket-number", "--body-file", self.write("body", "Part of #184\n"))
        self.assertEqual((code, out), (0, "184\n"))

    def test_ticket_number_flag_fails_without_one_reference(self):
        for body in ("see #7", "Closes #5 and Part of #6"):
            with self.subTest(body=body):
                code, out, err = self.run_main("--ticket-number", "--body-file", self.write("body", body))
                self.assertEqual((code, out), (1, ""))
                self.assertIn("ticket references", err)

    def test_script_runs_from_the_command_line(self):
        repo = self.repo_with_config()
        env = {**os.environ, "PYTHONPATH": str(ROOT / "tests" / "stand_ins")}
        result = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "check_pr.py"), "--repo-dir", str(repo), *self.inputs()],
            capture_output=True, text=True, env=env, check=False,
        )  # fmt: skip
        self.assertEqual((result.returncode, result.stdout), (0, "PASS ticket-ref\nPASS branch\nPASS title\n"))


class ConfigSourceTest(TempDirCase):
    @classmethod
    def setUpClass(cls):
        """Build one repository: the base commit has the config, the head commit adds an owner."""
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.repo = Path(tmp.name)
        git(cls.repo, "init", "-q", "-b", "main", "--template=")
        (cls.repo / ".claude").mkdir()
        (cls.repo / "conf").mkdir()
        (cls.repo / ".claude" / "keel.toml").write_text(CONFIG_TOML, encoding="utf-8")
        (cls.repo / "conf" / "bad.toml").write_text(CONFIG_TOML + "\n[\n", encoding="utf-8")
        git(cls.repo, "add", ".")
        git(cls.repo, "commit", "-q", "-m", "base")
        cls.base = git(cls.repo, "rev-parse", "HEAD")
        head_config = CONFIG_TOML.replace('owners = ["quiet-node"]', 'owners = ["quiet-node", "stranger"]')
        (cls.repo / ".claude" / "keel.toml").write_text(head_config, encoding="utf-8")
        git(cls.repo, "commit", "-q", "-am", "head")

    def inputs(self):
        """Flags for a pull request whose ticket was written by 'stranger'."""
        return [
            "--title-file", self.write("title", "fix: count once"),
            "--body-file", self.write("body", "Closes #184"),
            "--branch-file", self.write("branch", "fix/184-x"),
            "--ticket-file", self.write("ticket.json", json.dumps(ticket(author="stranger"))),
        ]  # fmt: skip

    def test_config_read_from_base(self):
        code, out, _ = self.run_main("--repo-dir", str(self.repo), "--config-ref", self.base, *self.inputs())
        self.assertEqual(code, 1)
        self.assertIn("FAIL ticket-ref: issue #184 is written by 'stranger', not an owner", out)

    def test_without_a_ref_the_checked_out_config_is_read(self):
        code, out, _ = self.run_main("--repo-dir", str(self.repo), *self.inputs())
        self.assertEqual((code, out), (0, "PASS ticket-ref\nPASS branch\nPASS title\n"))

    def test_config_path_names_the_file_under_the_ref(self):
        code, out, err = self.run_main(
            "--repo-dir", str(self.repo), "--config-ref", self.base, "--config", "conf/other.toml", *self.inputs()
        )
        self.assertEqual((code, out), (2, ""))
        self.assertIn("conf/other.toml", err)

    def test_invalid_config_at_the_ref_exits_2(self):
        code, out, err = self.run_main(
            "--repo-dir", str(self.repo), "--config-ref", self.base, "--config", "conf/bad.toml", *self.inputs()
        )
        self.assertEqual((code, out), (2, ""))
        self.assertTrue(err.startswith("config error: "), err)
        self.assertIn(f"{self.base}:conf/bad.toml: invalid TOML", err)

    def test_missing_commit_types_exits_2(self):
        repo = self.repo_with_config(CONFIG_TOML.split("[commits]")[0])
        code, out, err = self.run_main("--repo-dir", str(repo), *self.inputs())
        self.assertEqual((code, out), (2, ""))
        self.assertIn("commits.types", err)

    def test_ref_that_looks_like_an_option_is_refused(self):
        code, out, err = self.run_main("--repo-dir", str(self.repo), "--config-ref=--output=x", *self.inputs())
        self.assertEqual((code, out), (2, ""))
        self.assertIn("--output=x", err)


if __name__ == "__main__":
    unittest.main()
