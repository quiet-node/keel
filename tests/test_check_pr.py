"""Tests for scripts/check_pr.py: the ticket, branch, and title checks and where the config comes from."""

import ast
import contextlib
import io
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import check_commit_title  # noqa: E402
import check_pr  # noqa: E402
import ticket_sections  # noqa: E402,F401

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


FULL = {
    **CONFIG,
    "labels": {"slice_plan": "slice-plan"},
    "pull_requests": {
        "size": {"limit": 500, "product_paths": ["src/**/*.rs"], "exclude": ["src/**/tests.rs"]}
    },
    "paths": {"harness": [".github/**"]},
    "tests": {"assertions": ["assert!", "assert_eq!"]},
    "tickets": {
        "types": {
            "feature": "feat", "bug": "fix", "docs": "docs", "tidy-up": "refactor",
            "rules": "chore", "test": "test", "perf": "perf",
        }
    },
}  # fmt: skip
ALL_UNCONFIGURED = "PASS ticket-ref\nPASS branch\nPASS title\nSKIP size\nPASS harness-alone\nSKIP tidy-up\n"
BASE_FLAGS = ["--base", "HEAD", "--head", "HEAD"]


def ticket(number=184, author="quiet-node", labels=(), body=""):
    """Return a ticket in the shape of the GitHub REST issues API."""
    return {"number": number, "user": {"login": author}, "labels": [{"name": n} for n in labels], "body": body}


def diff(added=None, paths=None, text="", base_tests=None, head_tests=None, repo_dir=".", links=(), link_targets=()):
    """Return what a pull request changes, as read_diff would read it.

    links are its changed symbolic link and submodule paths; link_targets the (link, target) pairs at base and head.
    """
    added = added or {}
    return check_pr.Diff(
        repo_dir=str(repo_dir), base="BASE", head="HEAD", added=added,
        paths=list(added if paths is None else paths), text=text,
        base_tests=base_tests, head_tests=head_tests, links=frozenset(links), link_targets=frozenset(link_targets),
    )  # fmt: skip


def lines(
    title="fix: count once", body="Closes #184", branch="fix/184-undo-mark", issue=None, config=CONFIG, change=None,
    config_path=".claude/keel.toml",
):
    """Run every check in process and return the printed lines."""
    issue = ticket() if issue is None else issue
    return check_pr.run_checks(title, body, branch, issue, config, change, config_path)


def git(repo, *args):
    """Run git in repo with the machine's git configuration ignored; return stdout."""
    result = subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True, check=True, env=GIT_ENV
    )
    return result.stdout.strip()


SHARED = None


def setUpModule():
    """Build the one git repository, holding CONFIG_TOML, that config-only tests read."""
    global SHARED
    tmp = tempfile.TemporaryDirectory()
    unittest.addModuleCleanup(tmp.cleanup)
    SHARED = Path(tmp.name)
    git(SHARED, "init", "-q", "-b", "main", "--template=")
    (SHARED / ".claude").mkdir()
    (SHARED / ".claude" / "keel.toml").write_text(CONFIG_TOML, encoding="utf-8")
    git(SHARED, "add", ".")
    git(SHARED, "commit", "-q", "-m", "base")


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

    def repo_with_config(self, toml=None):
        """Return a repository holding .claude/keel.toml: the shared one, or a plain directory with toml."""
        if toml is None:
            return SHARED
        self.write("repo/.claude/keel.toml", toml)
        return self.tmp / "repo"

    def run_main(self, *argv):
        """Run main in process; return (exit code, stdout, stderr)."""
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = check_pr.main([*argv, *BASE_FLAGS])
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

    def test_lone_surrogate_in_a_branch_is_escaped_and_printable(self):
        (line,) = [line for line in lines(branch="fix/184-\ud800x") if line.startswith("FAIL branch")]
        self.assertEqual(
            line, "FAIL branch: branch slug '\\ud800x' is not lowercase letters, digits, and hyphens"
        )
        line.encode("utf-8")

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
            (code, out, err), (0, ALL_UNCONFIGURED, "")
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
                "SKIP size",
                "PASS harness-alone",
                "SKIP tidy-up",
            ],
        )

    def test_event_path_gives_title_body_and_branch(self):
        repo = self.repo_with_config()
        event = {"pull_request": {"title": "fix: count once", "body": "Closes #184", "head": {"ref": "fix/184-x"}}}
        flags = ["--event-path", self.write("event.json", json.dumps(event)),
                 "--ticket-file", self.write("ticket.json", json.dumps(ticket()))]  # fmt: skip
        code, out, _ = self.run_main("--repo-dir", str(repo), *flags)
        self.assertEqual((code, out), (0, ALL_UNCONFIGURED))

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
        result = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "check_pr.py"), "--repo-dir", str(repo), *BASE_FLAGS, *self.inputs()],
            capture_output=True, text=True, check=False,
        )  # fmt: skip
        self.assertEqual((result.returncode, result.stdout), (0, ALL_UNCONFIGURED))


class ConfigSourceTest(TempDirCase):
    @classmethod
    def setUpClass(cls):
        """Build one repository: the base commit has the config, the head commit adds an owner."""
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.repo = Path(tmp.name)
        git(cls.repo, "init", "-q", "-b", "main", "--template=")
        for directory in (".claude", "conf", "src"):
            (cls.repo / directory).mkdir()
        base_config = CONFIG_TOML + '[pull_requests.size]\nlimit = 500\nproduct_paths = ["src/**/*.rs"]\n'
        (cls.repo / ".claude" / "keel.toml").write_text(base_config, encoding="utf-8")
        (cls.repo / "conf" / "bad.toml").write_text(CONFIG_TOML + "\n[\n", encoding="utf-8")
        (cls.repo / "conf" / "keel.toml").write_text(base_config, encoding="utf-8")
        git(cls.repo, "add", ".")
        git(cls.repo, "commit", "-q", "-m", "base")
        cls.base = git(cls.repo, "rev-parse", "HEAD")
        head_config = base_config.replace('owners = ["quiet-node"]', 'owners = ["quiet-node", "stranger"]')
        (cls.repo / ".claude" / "keel.toml").write_text(head_config.replace("limit = 500", "limit = 9999"), encoding="utf-8")
        (cls.repo / "src" / "a.rs").write_text("line\n" * 600, encoding="utf-8")
        (cls.repo / "conf" / "keel.toml").write_text(head_config, encoding="utf-8")
        git(cls.repo, "add", "-A")
        git(cls.repo, "commit", "-q", "-m", "head")
        cls.head = git(cls.repo, "rev-parse", "HEAD")

    def inputs(self):
        """Flags for a pull request whose ticket was written by 'stranger'."""
        return [
            "--title-file", self.write("title", "fix: count once"),
            "--body-file", self.write("body", "Closes #184"),
            "--branch-file", self.write("branch", "fix/184-x"),
            "--ticket-file", self.write("ticket.json", json.dumps(ticket(author="stranger"))),
        ]  # fmt: skip

    def run_pull_request(self, *flags):
        """Run main on the base...head change of the class repository, as a pull request would be."""
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = check_pr.main(["--repo-dir", str(self.repo), "--base", self.base, "--head", self.head, *flags, *self.inputs()])
        return code, out.getvalue(), err.getvalue()

    def test_config_read_from_base(self):
        """The head adds an owner and raises the size limit to 9999; the base rules still apply."""
        code, out, err = self.run_pull_request("--config-ref", self.base)
        self.assertEqual(code, 1, err)
        self.assertIn("FAIL ticket-ref: issue #184 is written by 'stranger', not an owner", out)
        self.assertIn("FAIL size: 600 product lines, limit 500", out)

    def test_harness_path_is_the_config_file_given_by_config(self):
        code, out, err = self.run_pull_request("--config-ref", self.base, "--config", "conf/keel.toml")
        self.assertEqual(code, 1, err)
        self.assertIn("FAIL harness-alone: changed harness paths [conf/keel.toml] together with other paths", out)

    def test_without_a_ref_the_checked_out_config_is_read(self):
        code, out, err = self.run_pull_request()
        self.assertIn("PASS ticket-ref", out)
        self.assertIn("PASS size", out)
        self.assertEqual([line for line in out.splitlines() if line.startswith("FAIL")],
                         ["FAIL harness-alone: changed harness paths [.claude/keel.toml] together with other paths [conf/keel.toml, src/a.rs]"])
        self.assertEqual(code, 1, err)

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



class SizeTest(TempDirCase):
    @classmethod
    def setUpClass(cls):
        """Build a repository: base holds config limit 500; head raises it and adds 600 lines."""
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.repo = Path(tmp.name)
        git(cls.repo, "init", "-q", "-b", "main", "--template=")
        for directory in (".claude", "src"):
            (cls.repo / directory).mkdir()
        config = CONFIG_TOML + '[pull_requests.size]\nlimit = 500\nproduct_paths = ["src/**/*.rs"]\n'
        (cls.repo / ".claude" / "keel.toml").write_text(config, encoding="utf-8")
        (cls.repo / "src" / "old.rs").write_text("old\n" * 100, encoding="utf-8")
        (cls.repo / "src" / "gone.rs").write_text("gone\n" * 1000, encoding="utf-8")
        git(cls.repo, "add", ".")
        git(cls.repo, "commit", "-q", "-m", "base")
        cls.base = git(cls.repo, "rev-parse", "HEAD")
        git(cls.repo, "switch", "-q", "-c", "moved")
        git(cls.repo, "mv", "src/old.rs", "src/new.rs")
        git(cls.repo, "commit", "-q", "-m", "move")
        cls.moved = git(cls.repo, "rev-parse", "HEAD")
        git(cls.repo, "switch", "-q", "main")
        (cls.repo / ".claude" / "keel.toml").write_text(config.replace("limit = 500", "limit = 9999"), encoding="utf-8")
        (cls.repo / "src" / "a.rs").write_text("line\n" * 600, encoding="utf-8")
        (cls.repo / "src" / "gone.rs").unlink()
        git(cls.repo, "add", "-A")
        git(cls.repo, "commit", "-q", "-m", "head")
        cls.head = git(cls.repo, "rev-parse", "HEAD")

    def size(self, added, issue=None):
        """Return the size line for a pull request that adds these lines per path."""
        result = lines(config=FULL, issue=issue, change=diff(added))
        return [line for line in result if " size" in line][0]

    def test_over_limit_fails(self):
        added = {"src/a.rs": 300, "src/b.rs": 250, "src/x/tests.rs": 400}
        self.assertEqual(self.size(added), "FAIL size: 550 product lines, limit 500")

    def test_exactly_limit_passes(self):
        self.assertEqual(self.size({"src/a.rs": 300, "src/b.rs": 200, "src/x/tests.rs": 400}), "PASS size")

    def test_slice_plan_label_allows(self):
        added = {"src/a.rs": 300, "src/b.rs": 250}
        self.assertEqual(self.size(added, ticket(labels=["bug", "slice-plan"])), "PASS size")

    def test_another_label_does_not_allow(self):
        added = {"src/a.rs": 300, "src/b.rs": 250}
        self.assertEqual(self.size(added, ticket(labels=["bug"])), "FAIL size: 550 product lines, limit 500")

    def test_deleted_lines_not_counted(self):
        added = check_pr.parse_numstat("500\t900\tsrc/a.rs\0")
        self.assertEqual(added, {"src/a.rs": 500})
        self.assertEqual(self.size(added), "PASS size")

    def test_binary_file_counts_zero(self):
        self.assertEqual(check_pr.parse_numstat("-\t-\tsrc/logo.rs\0"), {"src/logo.rs": 0})

    def test_path_with_a_tab_or_space_is_read_whole(self):
        self.assertEqual(check_pr.parse_numstat("3\t0\tsrc/a b\tc.rs\0"), {"src/a b\tc.rs": 3})

    def test_unconfigured_size_is_skipped(self):
        self.assertIn("SKIP size", lines(config=CONFIG, change=diff({"src/a.rs": 9999})))

    def test_numstat_from_real_git_repo(self):
        change = check_pr.read_diff(str(self.repo), self.base, self.head)
        self.assertEqual(change.added, {".claude/keel.toml": 1, "src/a.rs": 600, "src/gone.rs": 0})
        self.assertIn("diff --git a/src/a.rs b/src/a.rs", change.text)

    def test_renamed_file_counts_in_full(self):
        change = check_pr.read_diff(str(self.repo), self.base, self.moved)
        self.assertEqual(change.added, {"src/new.rs": 100, "src/old.rs": 0})
        self.assertEqual(change.paths, ["src/new.rs", "src/old.rs"])


class HarnessTest(TempDirCase):
    def harness(self, paths, config=FULL, links=()):
        """Return the harness-alone line for a pull request that changes these paths; links are symbolic links."""
        result = lines(config=config, change=diff(paths=paths, repo_dir=self.tmp, links=links))
        return [line for line in result if "harness-alone" in line][0]

    def test_mixed_paths_fail_naming_both_groups(self):
        self.assertEqual(
            self.harness([".github/workflows/ci.yml", "src/a.rs"]),
            "FAIL harness-alone: changed harness paths [.github/workflows/ci.yml] "
            "together with other paths [src/a.rs]",
        )

    def test_only_harness_paths_pass(self):
        self.assertEqual(self.harness([".github/workflows/ci.yml"]), "PASS harness-alone")

    def test_no_harness_path_passes(self):
        self.assertEqual(self.harness(["src/a.rs", "README.md"]), "PASS harness-alone")

    def test_no_change_passes(self):
        self.assertEqual(self.harness([]), "PASS harness-alone")

    def test_config_file_is_always_a_harness_path(self):
        config = {**FULL, "paths": {"harness": []}}
        self.assertEqual(
            self.harness([".claude/keel.toml", "README.md"], config),
            "FAIL harness-alone: changed harness paths [.claude/keel.toml] together with other paths [README.md]",
        )
        self.assertEqual(self.harness([".claude/keel.toml", "README.md"], CONFIG)[:4], "FAIL")

    def test_control_characters_in_a_path_are_escaped(self):
        result = lines(config=FULL, change=diff(paths=[".github/a\nb.yml", "src/x\r.rs"], repo_dir=self.tmp))
        self.assertIn(
            "FAIL harness-alone: changed harness paths [.github/a\\u000ab.yml] together with other paths [src/x\\u000d.rs]",
            result,
        )
        for line in result:
            self.assertEqual(line.splitlines(), [line])

    def test_config_file_named_by_config_path_is_the_harness_path(self):
        change = diff(paths=["conf/keel.toml", "README.md"], repo_dir=self.tmp)
        result = lines(config=CONFIG, change=change, config_path="conf/keel.toml")
        self.assertIn(
            "FAIL harness-alone: changed harness paths [conf/keel.toml] together with other paths [README.md]", result
        )

    def test_config_path_is_compared_normalized(self):
        change = diff(paths=["conf/keel.toml", "README.md"], repo_dir=self.tmp)
        result = lines(config=CONFIG, change=change, config_path="./conf//keel.toml")
        self.assertTrue(any(line.startswith("FAIL harness-alone") for line in result), result)

    def test_default_config_file_is_not_harness_when_config_path_differs(self):
        change = diff(paths=[".claude/keel.toml", "README.md"], repo_dir=self.tmp)
        result = lines(config=CONFIG, change=change, config_path="conf/keel.toml")
        self.assertIn("PASS harness-alone", result)

    def test_check_command_exit_0_passes(self):
        config = self.with_command("0")
        self.assertEqual(self.harness(["src/a.rs", "README.md"], config), "PASS harness-alone")

    def test_globs_count_with_check_command(self):
        config = self.with_command("0", paths=False)
        self.assertEqual(
            self.harness([".github/ci.yml", "src/a.rs"], config),
            "FAIL harness-alone: changed harness paths [.github/ci.yml] together with other paths [src/a.rs]",
        )
        self.assertEqual(self.harness([".Claude/Keel.toml", "src/a.rs"], config)[:4], "FAIL")

    def test_printed_paths_count_with_exit_0(self):
        self.assertEqual(
            self.harness(["a", "src/a.rs"], self.with_command("0", quiet=True)),
            "FAIL harness-alone: changed harness paths [a] together with other paths [src/a.rs]",
        )

    def repo(self, name):
        """Return a new git repository under the temp dir."""
        repo = self.tmp / name
        git(repo.parent, "init", "-q", "-b", "main", "--template=", str(repo))
        return repo

    def commit(self, repo, files=(), links=(), remove=()):
        """Write files {path: text} and links {path: target}, remove paths, commit everything; return the hash."""
        for path, text in dict(files).items():
            (repo / path).parent.mkdir(parents=True, exist_ok=True)
            (repo / path).write_text(text, encoding="utf-8")
        for path, target in dict(links).items():
            (repo / path).parent.mkdir(parents=True, exist_ok=True)
            (repo / path).symlink_to(target)
        for path in remove:
            (repo / path).unlink()
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "--allow-empty", "-m", "c")
        return git(repo, "rev-parse", "HEAD")

    def link_change(self, base_files, base_links, head_files, harness):
        """Return the harness-alone line for a real change from base_files and base_links to head_files."""
        repo = self.repo("t")
        base = self.commit(repo, base_files, base_links)
        head = self.commit(repo, head_files)
        config = {**FULL, "paths": {"harness": harness}}
        return [line for line in lines(config=config, change=check_pr.read_diff(str(repo), base, head)) if "harness-alone" in line][0]

    def test_target_of_a_harness_link_is_harness(self):
        line = self.link_change(
            {"AGENTS.md": "a\n", "src/a.rs": "x\n"}, {"CLAUDE.md": "AGENTS.md"},
            {"AGENTS.md": "b\n", "src/a.rs": "y\n"}, ["CLAUDE.md"],
        )
        self.assertEqual(line, "FAIL harness-alone: changed harness paths [AGENTS.md] together with other paths [src/a.rs]")

    def test_target_folder_of_a_harness_link_is_harness(self):
        line = self.link_change(
            {"ci/workflows/x.yml": "a\n", "src/a.rs": "x\n"}, {".github": "ci"},
            {"ci/workflows/x.yml": "b\n", "src/a.rs": "y\n"}, [".github/**"],
        )
        self.assertEqual(
            line, "FAIL harness-alone: changed harness paths [ci/workflows/x.yml] together with other paths [src/a.rs]"
        )

    def test_target_of_a_plain_link_is_not_harness(self):
        line = self.link_change(
            {"README.md": "a\n", "src/a.rs": "x\n"}, {"docs/x.md": "../README.md"},
            {"README.md": "b\n", "src/a.rs": "y\n"}, [".github/**"],
        )
        self.assertEqual(line, "PASS harness-alone")

    def test_target_of_a_harness_link_with_check_command(self):
        repo = self.repo("cmd")
        base = self.commit(repo, {"AGENTS.md": "a\n", "src/a.rs": "x\n"}, {"CLAUDE.md": "AGENTS.md"})
        head = self.commit(repo, {"AGENTS.md": "b\n", "src/a.rs": "y\n"})
        config = {**self.with_command("0", paths=False), "paths": {**self.with_command("0", paths=False)["paths"], "harness": ["CLAUDE.md"]}}
        result = lines(config=config, change=check_pr.read_diff(str(repo), base, head))
        self.assertIn("FAIL harness-alone: changed harness paths [AGENTS.md] together with other paths [src/a.rs]", result)

    def test_target_through_a_folder_link_is_harness(self):
        line = self.link_change(
            {"real/AGENTS.md": "a\n", "src/a.rs": "x\n"}, {"CLAUDE.md": "d/AGENTS.md", "d": "real"},
            {"real/AGENTS.md": "b\n", "src/a.rs": "y\n"}, ["CLAUDE.md"],
        )
        self.assertEqual(
            line, "FAIL harness-alone: changed harness paths [real/AGENTS.md] together with other paths [src/a.rs]"
        )

    def test_dot_dot_after_a_folder_link_leaves_the_link_target(self):
        base = {"AGENTS.md": "decoy\n", "sub/AGENTS.md": "a\n", "sub/deep/x": "x\n", "src/a.rs": "x\n"}
        line = self.link_change(
            base, {"CLAUDE.md": "d/../AGENTS.md", "d": "sub/deep"},
            {"sub/AGENTS.md": "b\n", "src/a.rs": "y\n"}, ["CLAUDE.md"],
        )
        self.assertEqual(
            line, "FAIL harness-alone: changed harness paths [sub/AGENTS.md] together with other paths [src/a.rs]"
        )

    def test_target_at_the_end_of_a_link_chain_is_harness(self):
        line = self.link_change(
            {"real.md": "a\n", "src/a.rs": "x\n"}, {"CLAUDE.md": "AGENTS.md", "AGENTS.md": "real.md"},
            {"real.md": "b\n", "src/a.rs": "y\n"}, ["CLAUDE.md"],
        )
        self.assertEqual(line, "FAIL harness-alone: changed harness paths [real.md] together with other paths [src/a.rs]")

    def test_target_of_a_link_inside_a_harness_link_folder_is_harness(self):
        line = self.link_change(
            {"ci/a.yml": "a\n", "wf/x.yml": "a\n", "src/a.rs": "x\n"}, {".github": "ci", "ci/workflows": "../wf"},
            {"wf/x.yml": "b\n", "src/a.rs": "y\n"}, [".github/**"],
        )
        self.assertEqual(line, "FAIL harness-alone: changed harness paths [wf/x.yml] together with other paths [src/a.rs]")

    def test_link_loops_end(self):
        line = self.link_change(
            {"docs/a.md": "a\n", "src/a.rs": "x\n"}, {"docs/self": ".", "loop": "loop", "CLAUDE.md": "loop"},
            {"docs/a.md": "b\n", "src/a.rs": "y\n"}, ["CLAUDE.md"],
        )
        self.assertEqual(line, "PASS harness-alone")

    def test_many_names_through_links_still_find_mixed_paths(self):
        line = self.link_change(
            {"CLAUDE.md": "a\n", "src/a.rs": "x\n"}, {"docs/x": "..", "docs/y": ".."},
            {"CLAUDE.md": "b\n", "src/a.rs": "y\n"}, ["CLAUDE.md"],
        )
        self.assertEqual(line, "FAIL harness-alone: changed harness paths [CLAUDE.md] together with other paths [src/a.rs]")

    def test_links_to_a_shared_parent_never_block_a_plain_change(self):
        line = self.link_change(
            {"README.md": "a\n", "src/a.rs": "x\n"}, {"tests/fx1/up": "..", "tests/fx2/up": ".."},
            {"README.md": "b\n", "src/a.rs": "y\n"}, ["CLAUDE.md"],
        )
        self.assertEqual(line, "PASS harness-alone")

    def test_target_of_a_link_named_by_a_folder_glob_is_harness(self):
        line = self.link_change(
            {"scripts/lib/x.sh": "a\n", "src/a.rs": "x\n"}, {"hooks/lib": "../scripts/lib"},
            {"scripts/lib/x.sh": "b\n", "src/a.rs": "y\n"}, ["hooks/*"],
        )
        self.assertEqual(
            line, "FAIL harness-alone: changed harness paths [scripts/lib/x.sh] together with other paths [src/a.rs]"
        )

    def test_link_inside_the_target_of_a_harness_link_carries_it(self):
        line = self.link_change(
            {"scripts/lib/a.sh": "a\n", "vendor/v/y.sh": "a\n", "src/a.rs": "x\n"},
            {"hooks/lib": "../scripts/lib", "scripts/lib/sub": "../../vendor/v"},
            {"vendor/v/y.sh": "b\n", "src/a.rs": "y\n"}, ["hooks/*"],
        )
        self.assertEqual(
            line, "FAIL harness-alone: changed harness paths [vendor/v/y.sh] together with other paths [src/a.rs]"
        )

    def tree_change(self, base, head, harness):
        """Return the harness-alone line for a change built with git plumbing.

        base and head map path bytes to (mode, content bytes); head holds only what changes. Plumbing
        builds names a case-insensitive or UTF-8-only file system cannot hold.
        """
        repo = self.repo("tree")
        revs = []
        for entries in (base, head):
            index = b""
            for path, (mode, content) in entries.items():
                blob = self.plumb(repo, content, "hash-object", "-w", "--stdin")
                index += mode + b" " + blob + b"\t" + path + b"\x00"
            self.plumb(repo, index, "update-index", "--add", "-z", "--index-info")
            git(repo, "commit", "-q", "-m", "c")
            revs.append(git(repo, "rev-parse", "HEAD"))
        config = {**FULL, "paths": {"harness": harness}}
        change = check_pr.read_diff(str(repo), *revs)
        return [line for line in lines(config=config, change=change) if "harness-alone" in line][0]

    def test_link_target_is_cut_at_a_nul_as_git_checks_it_out(self):
        line = self.tree_change(
            {
                b"hooks/lib": (b"120000", b"../scripts/lib\x00junk"),
                b"scripts/lib/x.sh": (b"100644", b"a\n"), b"src/a.rs": (b"100644", b"x\n"),
            },
            {b"scripts/lib/x.sh": (b"100644", b"b\n"), b"src/a.rs": (b"100644", b"y\n")},
            ["hooks/*"],
        )
        self.assertEqual(
            line, "FAIL harness-alone: changed harness paths [scripts/lib/x.sh] together with other paths [src/a.rs]"
        )

    def test_link_that_names_itself_in_another_case_never_blocks_a_plain_change(self):
        line = self.tree_change(
            {b"h": (b"120000", b"H/../H/x"), b"README.md": (b"100644", b"a\n"), b"src/a.rs": (b"100644", b"x\n")},
            {b"README.md": (b"100644", b"b\n"), b"src/a.rs": (b"100644", b"y\n")},
            [".github/**"],
        )
        self.assertEqual(line, "PASS harness-alone")

    def test_looping_link_in_another_case_does_not_hide_a_harness_target(self):
        line = self.tree_change(
            {
                b".github": (b"120000", b"ci"), b"CI": (b"120000", b"ci/../CI"),
                b"ci/workflows/x.yml": (b"100644", b"a\n"), b"src/a.rs": (b"100644", b"x\n"),
            },
            {b"ci/workflows/x.yml": (b"100644", b"b\n"), b"src/a.rs": (b"100644", b"y\n")},
            [".github/**"],
        )
        self.assertEqual(
            line, "FAIL harness-alone: changed harness paths [ci/workflows/x.yml] together with other paths [src/a.rs]"
        )

    def test_link_in_another_case_does_not_hide_a_harness_target(self):
        line = self.tree_change(
            {
                b"CLAUDE.md": (b"120000", b"AGENTS.md"), b"claude.md": (b"120000", b"decoy.md"),
                b"AGENTS.md": (b"100644", b"a\n"), b"decoy.md": (b"100644", b"d\n"), b"src/a.rs": (b"100644", b"x\n"),
            },
            {b"AGENTS.md": (b"100644", b"b\n"), b"src/a.rs": (b"100644", b"y\n")},
            ["CLAUDE.md"],
        )
        self.assertEqual(line, "FAIL harness-alone: changed harness paths [AGENTS.md] together with other paths [src/a.rs]")

    def test_link_named_like_a_folder_does_not_hide_a_harness_target(self):
        line = self.tree_change(
            {
                b"CLAUDE.md": (b"120000", b"Rules/main.md"), b"rules": (b"120000", b"decoy"),
                b"Rules/main.md": (b"100644", b"a\n"), b"src/a.rs": (b"100644", b"x\n"),
            },
            {b"Rules/main.md": (b"100644", b"b\n"), b"src/a.rs": (b"100644", b"y\n")},
            ["CLAUDE.md"],
        )
        self.assertEqual(
            line, "FAIL harness-alone: changed harness paths [Rules/main.md] together with other paths [src/a.rs]"
        )
        line = self.tree_change(
            {
                b"CLAUDE.md": (b"120000", b"d\xfe/main.md"), b"d\xff": (b"120000", b"decoy"),
                b"d\xfe/main.md": (b"100644", b"a\n"), b"src/a.rs": (b"100644", b"x\n"),
            },
            {b"d\xfe/main.md": (b"100644", b"b\n"), b"src/a.rs": (b"100644", b"y\n")},
            ["CLAUDE.md"],
        )
        self.assertTrue(line.startswith("FAIL harness-alone: changed harness paths [d"), line)

    def plumb(self, repo, stdin, *args):
        """Run git in repo on bytes, for names that are not UTF-8; return stdout stripped."""
        return subprocess.run(
            ["git", "-C", str(repo), *args], input=stdin, capture_output=True, check=True, env=GIT_ENV
        ).stdout.strip()

    def test_link_target_that_is_not_utf_8_is_harness(self):
        repo = self.repo("bytes")
        self.commit(repo, {"src/a.rs": "x\n"})
        target = self.plumb(repo, b"ci\xff", "hash-object", "-w", "--stdin")
        old = self.plumb(repo, b"a\n", "hash-object", "-w", "--stdin")
        entries = b"120000 " + target + b"\t.github\x00100644 " + old + b"\tci\xff/w.yml\x00"
        self.plumb(repo, entries, "update-index", "--add", "-z", "--index-info")
        git(repo, "commit", "-q", "-m", "base")
        base = git(repo, "rev-parse", "HEAD")
        new = self.plumb(repo, b"b\n", "hash-object", "-w", "--stdin")
        self.plumb(repo, b"100644 " + new + b"\tci\xff/w.yml\0", "update-index", "-z", "--index-info")
        (repo / "src" / "a.rs").write_text("y\n", encoding="utf-8")
        git(repo, "add", "src/a.rs")
        git(repo, "commit", "-q", "-m", "head")
        config = {**FULL, "paths": {"harness": [".github/**"]}}
        change = check_pr.read_diff(str(repo), base, git(repo, "rev-parse", "HEAD"))
        line = [line for line in lines(config=config, change=change) if "harness-alone" in line][0]
        self.assertTrue(line.startswith("FAIL harness-alone: changed harness paths [ci"), line)

    def test_submodule_hidden_by_gitmodules_is_harness(self):
        repo = self.repo("hidden")
        gitmodules = '[submodule "x"]\n\tpath = vendor/x\n\turl = ./x\n\tignore = all\n'
        base = self.commit(repo, {".gitmodules": gitmodules, "src/a.rs": "x\n"})
        (repo / "src" / "a.rs").write_text("y\n", encoding="utf-8")
        git(repo, "update-index", "--add", "--cacheinfo", f"160000,{base},vendor/x")
        git(repo, "add", "src/a.rs")
        git(repo, "commit", "-q", "-m", "sub")
        change = check_pr.read_diff(str(repo), base, git(repo, "rev-parse", "HEAD"))
        self.assertIn("vendor/x", change.links)
        self.assertIn(
            "FAIL harness-alone: changed harness paths [vendor/x] together with other paths [src/a.rs]",
            lines(config=FULL, change=change),
        )

    def test_submodule_is_harness(self):
        repo = self.repo("sub")
        base = self.commit(repo, {"src/a.rs": "x\n"})
        (repo / "src" / "a.rs").write_text("y\n", encoding="utf-8")
        git(repo, "update-index", "--add", "--cacheinfo", f"160000,{base},vendor/x")
        git(repo, "add", "src/a.rs")
        git(repo, "commit", "-q", "-m", "sub")
        change = check_pr.read_diff(str(repo), base, git(repo, "rev-parse", "HEAD"))
        self.assertIn("vendor/x", change.links)
        self.assertIn(
            "FAIL harness-alone: changed harness paths [vendor/x] together with other paths [src/a.rs]",
            lines(config=FULL, change=change),
        )

    def test_check_command_failure_lists_its_paths_and_keeps_its_stderr(self):
        config = self.with_command("3")
        self.assertEqual(
            self.harness(["src/a.rs"], config),
            "FAIL harness-alone: harness check command exited 3: harness paths [a, b] | got BASE HEAD | second line",
        )

    def test_check_command_nul_separated_paths_print_without_raw_nuls(self):
        config = self.with_command("1", quiet=True)
        line = self.harness(["src/a.rs"], config)
        self.assertEqual(line, "FAIL harness-alone: harness check command exited 1: harness paths [a, b]")
        self.assertNotIn("\0", line)

    def test_check_command_without_paths_shows_only_stderr(self):
        config = self.with_command("2", paths=False)
        self.assertEqual(
            self.harness(["src/a.rs"], config),
            "FAIL harness-alone: harness check command exited 2: got BASE HEAD | second line",
        )

    def test_config_file_in_another_case_is_harness(self):
        config = {**FULL, "paths": {"harness": []}}
        self.assertEqual(
            self.harness([".Claude/keel.toml", "src/a.rs"], config),
            "FAIL harness-alone: changed harness paths [.Claude/keel.toml] together with other paths [src/a.rs]",
        )
        self.assertEqual(self.harness([".claude/KEEL.toml", "src/a.rs"], self.with_command("0"))[:4], "FAIL")

    def test_symlink_is_harness(self):
        repo = self.tmp / "links"
        git(repo.parent, "init", "-q", "-b", "main", "--template=", str(repo))
        (repo / "src").mkdir()
        (repo / "src" / "a.rs").write_text("fn a() {}\n", encoding="utf-8")
        git(repo, "add", ".")
        git(repo, "commit", "-q", "-m", "base")
        base = git(repo, "rev-parse", "HEAD")
        (repo / "docs").mkdir()
        (repo / "docs" / "x.md").symlink_to("../.claude/settings.json")
        (repo / "src" / "a.rs").write_text("fn a() { 1; }\n", encoding="utf-8")
        git(repo, "add", ".")
        git(repo, "commit", "-q", "-m", "link")
        change = check_pr.read_diff(str(repo), base, git(repo, "rev-parse", "HEAD"))
        self.assertEqual(change.links, {"docs/x.md"})
        result = lines(config=FULL, change=change)
        self.assertIn(
            "FAIL harness-alone: changed harness paths [docs/x.md] together with other paths [src/a.rs]", result
        )

    def test_symlink_is_harness_with_check_command(self):
        config = self.with_command("0", paths=False)
        line = self.harness(["docs/x.md", "src/a.rs"], config, links=["docs/x.md"])
        self.assertEqual(
            line, "FAIL harness-alone: changed harness paths [docs/x.md] together with other paths [src/a.rs]"
        )

    def test_symlink_alone_passes(self):
        self.assertEqual(self.harness(["docs/x.md"], links=["docs/x.md"]), "PASS harness-alone")

    def test_removed_symlink_is_harness(self):
        repo = self.tmp / "gone"
        git(repo.parent, "init", "-q", "-b", "main", "--template=", str(repo))
        (repo / "docs").mkdir()
        (repo / "docs" / "x.md").symlink_to("../README.md")
        (repo / "src").mkdir()
        (repo / "src" / "a.rs").write_text("fn a() {}\n", encoding="utf-8")
        git(repo, "add", ".")
        git(repo, "commit", "-q", "-m", "base")
        base = git(repo, "rev-parse", "HEAD")
        (repo / "docs" / "x.md").unlink()
        (repo / "src" / "a.rs").write_text("fn a() { 1; }\n", encoding="utf-8")
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", "unlink")
        change = check_pr.read_diff(str(repo), base, git(repo, "rev-parse", "HEAD"))
        self.assertEqual(change.links, {"docs/x.md"})
        self.assertIn(
            "FAIL harness-alone: changed harness paths [docs/x.md] together with other paths [src/a.rs]",
            lines(config=FULL, change=change),
        )

    def test_check_command_still_treats_the_config_file_as_harness(self):
        config = self.with_command("0")
        self.assertEqual(self.harness([".claude/keel.toml", "src/a.rs"], config)[:4], "FAIL")

    def test_check_command_is_not_run_by_a_shell(self):
        config = self.with_command("0")
        change = check_pr.Diff(
            repo_dir=str(self.tmp), base="a;touch pwned", head="b", added={}, paths=["src/a.rs"], text=""
        )
        result = lines(config=config, change=change)
        self.assertIn("PASS harness-alone", result)
        self.assertFalse((self.tmp / "pwned").exists())

    def test_missing_check_command_fails(self):
        config = {**FULL, "paths": {"harness_check_command": "no-such-program-keel {base} {head}"}}
        self.assertTrue(self.harness(["src/a.rs"], config).startswith("FAIL harness-alone: "))

    def with_command(self, exit_code, quiet=False, paths=True):
        """Return a config whose check command is a temporary script.

        The script prints the paths a, b NUL-terminated on stdout, then "got <base> <head>" and a second line
        on stderr, and exits with exit_code. quiet leaves stderr empty; paths=False leaves stdout empty.
        """
        script = self.write(
            "check.py",
            "import sys\n"
            f"if {paths!r}: sys.stdout.write('a\\0b\\0')\n"
            f"if not {quiet!r}: sys.stderr.write(f'got {{sys.argv[1]}} {{sys.argv[2]}}\\nsecond line\\n')\n"
            "sys.exit(int(sys.argv[3]))\n",
        )
        command = f"{shlex.quote(sys.executable)} {shlex.quote(script)} {{base}} {{head}} {exit_code}"
        return {**FULL, "paths": {"harness": [".github/**"], "harness_check_command": command}}


TIDY_TICKET = ticket(body="## Type\n\ntidy-up\n\n## Goal\n\nx\n")
EDIT_DIFF = "diff --git a/src/a.rs b/src/a.rs\n--- a/src/a.rs\n+++ b/src/a.rs\n@@ -1 +1 @@\n-    let x = 1;\n+    let y = 1;\n"
ASSERT_DIFF = EDIT_DIFF.replace("let y = 1;", "assert_eq!(x, 2);")
NAMES = "a::one\na::two\n"


class TidyUpTest(TempDirCase):
    def tidy(self, text=EDIT_DIFF, base_tests=NAMES, head_tests=NAMES, issue=TIDY_TICKET, config=FULL, branch="fix/184-x"):
        """Return the tidy-up line for a pull request on a tidy-up ticket."""
        change = diff(text=text, base_tests=base_tests, head_tests=head_tests)
        result = lines(branch=branch, title="fix: tidy x", config=config, issue=issue, change=change)
        return [line for line in result if "tidy-up" in line][0]

    def test_same_names_pass(self):
        self.assertEqual(self.tidy(), "PASS tidy-up")

    def test_renamed_test_fails(self):
        self.assertEqual(
            self.tidy(head_tests="a::one\na::new\n"),
            "FAIL tidy-up: test names differ: removed [a::two], added [a::new]",
        )

    def test_added_and_removed_names_are_sorted_lists(self):
        self.assertEqual(
            self.tidy(base_tests="b\na\n", head_tests="d\nc\n"),
            "FAIL tidy-up: test names differ: removed [a, b], added [c, d]",
        )

    def test_changed_assertion_fails(self):
        self.assertEqual(
            self.tidy(text=ASSERT_DIFF),
            "FAIL tidy-up: changed assertion line: src/a.rs: +    assert_eq!(x, 2);",
        )

    def test_removed_assertion_fails_and_every_problem_is_listed(self):
        text = EDIT_DIFF.replace("let x = 1;", "assert!(x);")
        self.assertEqual(
            self.tidy(text=text, head_tests="a::one\n"),
            "FAIL tidy-up: test names differ: removed [a::two], added []; "
            "changed assertion line: src/a.rs: -    assert!(x);",
        )

    def test_hunk_content_that_looks_like_a_header_is_content(self):
        text = EDIT_DIFF.replace("-    let x = 1;", "--- assert!(x)")
        self.assertIn("changed assertion line: src/a.rs: --- assert!(x)", self.tidy(text=text))

    def test_line_separators_inside_a_changed_line_do_not_hide_an_assertion(self):
        """Python's splitlines also breaks at these; git does not, so neither may the check."""
        separators = {"cr": "\r", "ff": "\x0c", "fs": "\x1c", "nel": "\x85", "ls": "\u2028", "ps": "\u2029"}
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        repo = Path(tmp.name)
        git(repo, "init", "-q", "-b", "main", "--template=")
        (repo / "src").mkdir()
        (repo / "src" / "keep.rs").write_text("keep\n", encoding="utf-8")
        git(repo, "add", ".")
        git(repo, "commit", "-q", "-m", "base")
        base = git(repo, "rev-parse", "HEAD")
        for name, separator in separators.items():
            with open(repo / "src" / f"{name}.rs", "w", encoding="utf-8", newline="") as handle:
                handle.write(f"// x{separator}assert!(true);\n")
        git(repo, "add", ".")
        git(repo, "commit", "-q", "-m", "head")
        change = check_pr.read_diff(str(repo), base, git(repo, "rev-parse", "HEAD"), NAMES, NAMES)
        problems = check_pr.tidy_up_problems(change, FULL)
        self.assertEqual(len(problems), len(separators), problems)
        for name in separators:
            with self.subTest(separator=name):
                self.assertTrue(any(f"src/{name}.rs" in problem for problem in problems), problems)

    def test_control_characters_in_a_reported_line_are_escaped(self):
        text = EDIT_DIFF.replace("let y = 1;", "assert!(x); \r::error::boom\x1b[31m\u2028")
        self.assertEqual(
            self.tidy(text=text),
            "FAIL tidy-up: changed assertion line: src/a.rs: "
            "+    assert!(x); \\u000d::error::boom\\u001b[31m\\u2028",
        )

    def test_token_in_a_changed_comment_counts(self):
        text = EDIT_DIFF.replace("let y = 1;", "let y = 1; // assert! here")
        self.assertEqual(
            self.tidy(text=text),
            "FAIL tidy-up: changed assertion line: src/a.rs: +    let y = 1; // assert! here",
        )

    def test_assertion_in_a_second_file_names_that_file(self):
        text = EDIT_DIFF + ASSERT_DIFF.replace("src/a.rs", "tests/b.rs")
        self.assertEqual(
            self.tidy(text=text),
            "FAIL tidy-up: changed assertion line: tests/b.rs: +    assert_eq!(x, 2);",
        )

    def test_no_assertion_tokens_configured_checks_names_only(self):
        config = {**FULL, "tests": {}}
        self.assertEqual(self.tidy(text=ASSERT_DIFF, config=config), "PASS tidy-up")

    def test_skipped_when_not_tidy_up(self):
        self.assertEqual(self.tidy(issue=ticket(body="## Type\n\nfeature\n")), "SKIP tidy-up")

    def test_skipped_with_a_reason_when_the_lists_are_missing(self):
        self.assertEqual(
            self.tidy(base_tests=None, head_tests=None),
            "SKIP tidy-up: --base-tests and --head-tests not given",
        )

    def test_branch_prefix_mapped_to_tidy_up_applies(self):
        issue = ticket(body="## Type\n\nfeature\n")
        self.assertEqual(self.tidy(issue=issue, branch="refactor/184-x", head_tests="a::one\n"),
                         "FAIL tidy-up: test names differ: removed [a::two], added []")

    def test_name_regex_selects_lines(self):
        noise_base = "running 2 tests\na::one: test\na::two: test\n2 tests, 0 benchmarks\n"
        noise_head = "a::one: test\na::two: test\n\nfinished in 0.1s\n"
        config = {**FULL, "tests": {"test_name_regex": r"^\S+: test$"}}
        self.assertEqual(self.tidy(base_tests=noise_base, head_tests=noise_head, config=config), "PASS tidy-up")
        self.assertTrue(self.tidy(base_tests=noise_base, head_tests=noise_head).startswith("FAIL tidy-up: test names differ"))

    def test_default_regex_takes_every_non_blank_line(self):
        self.assertEqual(self.tidy(base_tests="a\n\n  \nb\n", head_tests="b\na\n"), "PASS tidy-up")

    def test_ticket_type_beyond_the_first_line_is_read(self):
        issue = ticket(body="## Type\n\ntidy-up (cleanup)\n")
        self.assertTrue(check_pr.is_tidy_up(issue, "fix/184-x", FULL))

    def test_is_tidy_up_by_ticket_type_or_mapped_prefix(self):
        feature = ticket(body="## Type\n\nfeature\n")
        self.assertTrue(check_pr.is_tidy_up(TIDY_TICKET, "fix/184-x", FULL))
        self.assertTrue(check_pr.is_tidy_up(feature, "refactor/184-x", FULL))
        self.assertFalse(check_pr.is_tidy_up(feature, "fix/184-x", FULL))
        self.assertFalse(check_pr.is_tidy_up(None, "fix/184-x", FULL))
        self.assertFalse(check_pr.is_tidy_up(feature, "refactor/184-x", CONFIG))

    def test_is_tidy_up_flag(self):
        for issue, expected in ((TIDY_TICKET, "true\n"), (ticket(body="## Type\n\nbug\n"), "false\n")):
            with self.subTest(expected=expected):
                code, out, _ = self.run_main(
                    "--is-tidy-up", "--repo-dir", str(SHARED),
                    "--branch-file", self.write("branch", "fix/184-x"),
                    "--ticket-file", self.write("ticket.json", json.dumps(issue)),
                )  # fmt: skip
                self.assertEqual((code, out), (0, expected))

    def test_name_lists_come_from_the_files(self):
        config = CONFIG_TOML + '[tickets.types]\nfeature = "feat"\nbug = "fix"\ndocs = "docs"\ntidy-up = "refactor"\nrules = "chore"\ntest = "test"\nperf = "perf"\n'
        repo = self.repo_with_config(config)
        flags = [
            "--title-file", self.write("title", "fix: tidy x"),
            "--body-file", self.write("body", "Part of #184"),
            "--branch-file", self.write("branch", "fix/184-x"),
            "--ticket-file", self.write("ticket.json", json.dumps(TIDY_TICKET)),
            "--base-tests", self.write("base.txt", "a\nb\n"),
            "--head-tests", self.write("head.txt", "a\nc\n"),
        ]  # fmt: skip
        git(self.tmp / "repo", "init", "-q", "-b", "main", "--template=")
        git(repo, "add", ".")
        git(repo, "commit", "-q", "-m", "base")
        code, out, _ = self.run_main("--repo-dir", str(repo), *flags)
        self.assertEqual(code, 1)
        self.assertIn("FAIL tidy-up: test names differ: removed [b], added [c]", out)

    def test_invalid_name_regex_exits_2(self):
        repo = self.repo_with_config(CONFIG_TOML + '[tests]\ntest_name_regex = "("\n')
        flags = [
            "--title-file", self.write("title", "fix: x"), "--body-file", self.write("body", "Closes #184"),
            "--branch-file", self.write("branch", "fix/184-x"),
        ]  # fmt: skip
        code, out, err = self.run_main("--repo-dir", str(repo), *flags)
        self.assertEqual((code, out), (2, ""))
        self.assertIn("tests.test_name_regex", err)



if __name__ == "__main__":
    unittest.main()
