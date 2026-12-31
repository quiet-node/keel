"""Tests for skills/pr-check/check_pr.py: the ticket, branch, title, size, and rules-alone checks.

The git tests build each history with plumbing commands in the index only, with fixed commit
dates, so the merge bases git picks are the same on every machine and no file system folds case.
"""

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
sys.path.insert(0, str(ROOT / "shared"))
sys.path.insert(0, str(ROOT / "skills" / "pr-check"))

import check_commit_title  # noqa: E402
import check_pr  # noqa: E402
import keel_config  # noqa: E402
import ticket_sections  # noqa: E402

CONFIG = {
    "project": {"owners": ["acme"]},
    "commits": {"scopes": ["ops"]},
    "branches": {"grandfathered": ["old/ci-tidy", "fix/9-old-name"]},
}
FULL = {
    **CONFIG,
    "labels": {"slice_plan": "slice-plan"},
    "pull_requests": {
        "size": {"limit": 500, "product_paths": ["src/**/*.rs"], "exclude": ["src/**/tests.rs"]}
    },
    "paths": {"rules": [".github/**"]},
}  # fmt: skip
GIT_ENV = {
    **os.environ,
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_SYSTEM": os.devnull,
    "GIT_AUTHOR_NAME": "Test",
    "GIT_AUTHOR_EMAIL": "test@example.com",
    "GIT_COMMITTER_NAME": "Test",
    "GIT_COMMITTER_EMAIL": "test@example.com",
}
ALL_PASS = "PASS ticket-ref\nPASS branch\nPASS title\nSKIP size\nPASS rules-alone\n"
EPOCH = 1704067200  # 2024-01-01T00:00:00Z
MISSING_CONFIG = (
    "the base commit {base} has no .claude/keel.toml: a pull request opened before Keel was adopted "
    "is judged from that commit, so update the branch with its base branch and run the check again"
)


def config_toml(rules=(), size=None, owners=("acme",)):
    """Return a keel.toml text with these rules globs and an optional size limit on src/**."""
    text = f"version = 1\n\n[project]\nowners = {json.dumps(list(owners))}\n"
    if rules:
        text += f"\n[paths]\nrules = {json.dumps(list(rules))}\n"
    if size is not None:
        text += f'\n[pull_requests.size]\nlimit = {size}\nproduct_paths = ["src/**"]\n'
    return text


def ticket(number=184, author="acme", labels=(), body="## Type\n\nfix\n"):
    """Return a ticket in the shape of the GitHub REST issues API."""
    return {"number": number, "user": {"login": author}, "labels": [{"name": n} for n in labels], "body": body}


def diff(added=None, paths=None, rules=()):
    """Return what a pull request changes, as main reads it from git."""
    added = added or {}
    return check_pr.Diff(added=added, paths=list(added if paths is None else paths), rules=list(rules))


def lines(title="fix: count once", body="Closes #184", branch="fix/184-undo-mark", issue=None, config=CONFIG, change=None):
    """Run every check in process and return the printed lines."""
    issue = ticket() if issue is None else issue
    return check_pr.run_checks(title, body, branch, issue, config, diff() if change is None else change)


class GitRepo:
    """A scratch repository built in the index only, with fixed commit dates."""

    def __init__(self, path):
        self.path = Path(path)
        self.path.mkdir(parents=True, exist_ok=True)
        self.tip = None
        self.day = 0
        self.git("init", "-q", "-b", "main", "--template=")
        self.git("config", "core.ignorecase", "false")

    def git(self, *args, stdin=None, env=None):
        """Run git in the repository; return stdout without its line end."""
        result = subprocess.run(
            ["git", "-C", str(self.path), *args],
            input=stdin, capture_output=True, text=True, check=True, env={**GIT_ENV, **(env or {})},
        )  # fmt: skip
        return result.stdout.strip()

    def put(self, path, text, mode="100644"):
        """Stage a blob holding text at path with mode."""
        blob = self.git("hash-object", "-w", "--stdin", stdin=text)
        self.git("update-index", "--add", "--cacheinfo", f"{mode},{blob},{path}")

    def link(self, path, target):
        """Stage a symbolic link at path pointing at target."""
        self.put(path, target, "120000")

    def gitlink(self, path, commit):
        """Stage a submodule entry at path recorded at commit."""
        self.git("update-index", "--add", "--cacheinfo", f"160000,{commit},{path}")

    def drop(self, path):
        """Remove path from the index."""
        self.git("update-index", "--force-remove", path)

    def start(self, rev):
        """Make rev the parent of the next commit and load its tree into the index."""
        self.git("read-tree", rev)
        self.tip = rev

    def commit(self, message="change", day=None, parents=None, tree=None):
        """Commit the index (or tree) on parents (default the tip); return the new commit hash."""
        self.day = self.day + 1 if day is None else day
        date = f"{EPOCH + self.day * 86400} +0000"
        tree = tree or self.git("write-tree")
        parents = [self.tip] if parents is None and self.tip else parents or []
        flags = [flag for parent in parents for flag in ("-p", parent)]
        env = {"GIT_AUTHOR_DATE": date, "GIT_COMMITTER_DATE": date}
        self.tip = self.git("commit-tree", tree, *flags, "-m", message, env=env)
        self.git("read-tree", self.tip)
        return self.tip

    def merge(self, other, ours=False, day=None):
        """Commit a merge of other into the tip: the git result, or the tip's own tree with ours."""
        tree = self.git("write-tree") if ours else self.git("merge-tree", "--write-tree", self.tip, other)
        return self.commit("merge", day=day, parents=[self.tip, other], tree=tree)


def base_repo(path, config, files=None):
    """Return (repo, base) where base holds config and files ({path: text})."""
    repo = GitRepo(path)
    repo.put(".claude/keel.toml", config)
    for name, text in (files or {"src/a.rs": "a\n"}).items():
        repo.put(name, text)
    return repo, repo.commit("base")


def t3_repo(path, config, inverse=False):
    """Build the criss-cross history of the merge-base bypass; return (repo, main tip, pull request tip).

    main holds one old merge M = merge(P2, P1), where P1 changed CLAUDE.md; since then main is
    linear. The pull request starts at P2, merges P1 keeping its own CLAUDE.md, then changes
    code, so a squash lands the old CLAUDE.md beside the code.
    """
    repo = GitRepo(path)
    repo.put(".claude/keel.toml", config)
    repo.put("CLAUDE.md", "Y\n")
    repo.put("src/a.rs", "a\n")
    init = repo.commit("init", day=1)
    p1_day, p2_day = (3, 2) if inverse else (2, 3)
    repo.put("CLAUDE.md", "X\n")
    p1 = repo.commit("P1 rules change", day=p1_day)
    repo.start(init)
    repo.put("src/d.rs", "d\n")
    p2 = repo.commit("P2", day=p2_day)
    repo.merge(p1, day=4)
    text = "d\n"
    for day in (5, 6, 7):
        text += f"{day}\n"
        repo.put("src/d.rs", text)
        main = repo.commit(f"squash {day}", day=day)
    repo.start(p2)
    repo.merge(p1, ours=True, day=8)
    repo.put("src/a.rs", "a\nc\n")
    head = repo.commit("feat: code", day=9)
    return repo, main, head


class TempDirCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)

    def write(self, name, text):
        """Write text to a new file called name in the temp dir and return its path as a string."""
        self.files = getattr(self, "files", 0) + 1
        path = self.tmp / "inputs" / str(self.files) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return str(path)

    def inputs(self, title="feat: add code", body="Closes #7", branch="feat/7-add-code", issue=None):
        """Write the three text inputs and the ticket; return the flags that name them."""
        issue = ticket(7, body="## Type\n\nfeat\n") if issue is None else issue
        return [
            "--title-file", self.write("title", title + "\n"),
            "--body-file", self.write("body", body),
            "--branch-file", self.write("branch", branch + "\n"),
            "--ticket-file", self.write("ticket.json", json.dumps(issue)),
        ]  # fmt: skip

    def run_main(self, *argv):
        """Run main in process; return (exit code, stdout, stderr)."""
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = check_pr.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def check(self, repo, base, head, *flags):
        """Run main on base and head of repo with the default inputs; return (exit code, stdout, stderr)."""
        flags = flags or self.inputs()
        return self.run_main("--repo-dir", str(repo.path), "--base", base, "--head", head, *flags)

    def rules_line(self, repo, base, head):
        """Return the rules-alone line of a run on base and head."""
        code, out, err = self.check(repo, base, head)
        self.assertNotEqual(code, 2, err)
        return [line for line in out.splitlines() if "rules-alone" in line][0]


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
        issue = {**ticket(), "pull_request": {"url": "https://api.github.com/repos/acme/app/pulls/184"}}
        result = lines(issue=issue)
        self.assertIn("FAIL ticket-ref: #184 is a pull request, not a ticket", result)

    def test_owner_author_passes_ignoring_case(self):
        self.assertIn("PASS ticket-ref", lines(issue=ticket(author="ACME")))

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

    def test_closing_keyword_forms_count(self):
        for body in ("fixes #184", "Resolved: #184", "close #184", "FIXED #184", "resolve #184", "Closes: #184"):
            with self.subTest(body=body):
                self.assertEqual(ticket_sections.ticket_numbers(body), [184])
                self.assertIn("PASS ticket-ref", lines(body=body))

    def test_fixes_beside_part_of_fails(self):
        result = lines(body="Part of #184\n\nFixes #9")
        self.assertIn("FAIL ticket-ref: found 2 ticket references", result)

    def test_reference_to_a_repository_fails(self):
        for body in ("Closes acme/other#184", "Fixes https://github.com/acme/other/issues/184"):
            with self.subTest(body=body):
                self.assertEqual(ticket_sections.ticket_numbers(body), [184])
                self.assertIn(
                    "FAIL ticket-ref: #184 names the repository 'acme/other': write #184 for a ticket of this repository",
                    lines(body=body),
                )

    def test_qualified_reference_beside_a_plain_one_counts_two(self):
        self.assertIn("FAIL ticket-ref: found 2 ticket references", lines(body="Part of #184, closes acme/app#9"))

    def test_long_whitespace_after_a_keyword_is_read_in_linear_time(self):
        body = "fixes" + " " * 60000 + "x"
        self.assertEqual(ticket_sections.ticket_numbers(body), [])


class BranchTest(unittest.TestCase):
    def test_matching_number_passes(self):
        self.assertIn("PASS branch", lines(branch="fix/184-undo-mark"))

    def test_number_differs_fails(self):
        result = lines(branch="fix/185-undo-mark")
        self.assertIn("FAIL branch: branch number 185 differs from ticket 184", result)

    def test_unknown_type_fails(self):
        result = lines(branch="bugfix/184-x")
        self.assertIn("FAIL branch: branch type 'bugfix' is not a commit type", result)

    def test_type_list_is_the_one_list(self):
        self.assertEqual(check_commit_title.TYPES, ("feat", "fix", "docs", "refactor", "test", "perf", "chore"))
        tree = ast.parse((ROOT / "skills" / "pr-check" / "check_pr.py").read_text(encoding="utf-8"))
        strings = {node.value for node in ast.walk(tree) if isinstance(node, ast.Constant)}
        self.assertFalse({"refactor", "perf"} & strings, "check_pr keeps no copy of the type list")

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
        self.assertIn("PASS branch", lines(branch="old/ci-tidy", title="chore: tidy ci"))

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

    def test_branch_type_differing_from_the_ticket_type_fails(self):
        result = lines(branch="feat/184-x", title="feat: x", issue=ticket(body="## Type\n\nfix\n"))
        self.assertIn("FAIL branch: branch type 'feat' differs from ticket type 'fix'", result)

    def test_ticket_without_a_type_fails_the_branch(self):
        for body in ("", None, "## Goal\n\nx\n"):
            with self.subTest(body=body):
                result = lines(issue=ticket(body=body))
                self.assertIn("FAIL branch: branch type 'fix' differs from ticket type ''", result)

    def test_ticket_type_is_read_from_its_type_section(self):
        self.assertIn("PASS branch", lines(issue=ticket(body="## Goal\n\nx\n\n## Type\n\nfix (bug)\n")))

    def test_ticket_type_skips_html_comments(self):
        body = "## Type\n<!-- one of: feat, fix -->\nchore\n"
        self.assertIn("PASS branch", lines(branch="chore/184-x", title="chore: x", issue=ticket(body=body)))

    def test_ticket_type_is_read_after_a_byte_order_mark(self):
        self.assertIn("PASS branch", lines(issue=ticket(body="\ufeff## Type\n\nfix\n")))

    def test_ticket_type_ignores_letter_case(self):
        self.assertIn("PASS branch", lines(issue=ticket(body="## Type\n\nFix\n")))

    def test_ticket_type_not_compared_when_the_ticket_is_unreadable(self):
        result = lines(issue={})
        self.assertIn("PASS branch", result)
        self.assertIn("FAIL ticket-ref: issue #184 could not be read", result)

    def test_grandfathered_branch_skips_the_ticket_type(self):
        result = lines(branch="old/ci-tidy", title="chore: tidy ci", issue=ticket(body="## Type\n\nfix\n"))
        self.assertIn("PASS branch", result)


class TypeLabelTest(unittest.TestCase):
    """The ticket type comes from the one `type:` label, else from the Type section."""

    def branch_line(self, labels=(), body="", branch="feat/184-x"):
        """Return the branch line of a ticket with these labels and body."""
        result = lines(branch=branch, title=f"{branch.split('/')[0]}: x", issue=ticket(labels=labels, body=body))
        return [line for line in result if line.split(":")[0].endswith("branch")][0]

    def test_the_label_names_the_type(self):
        self.assertEqual(self.branch_line(["type: feat", "size: S"]), "PASS branch")

    def test_the_label_wins_over_the_type_section(self):
        self.assertEqual(self.branch_line(["type: feat"], "## Type\n\nfix\n"), "PASS branch")

    def test_the_label_ignores_letter_case(self):
        self.assertEqual(self.branch_line(["Type: Feat"]), "PASS branch")

    def test_a_label_that_only_folds_to_a_type_label_is_refused(self):
        for label in ("type: \ufb01x", "type: te\u017ft", "type: te\ufb06", "type: \ufb00eat", "TYPE: \ufb01X"):
            with self.subTest(label=label):
                self.assertIn("FAIL branch: unknown type label", self.branch_line([label], "## Type\n\nfeat\n"))

    def test_branch_differing_from_the_label_fails(self):
        self.assertEqual(self.branch_line(["type: fix"]), "FAIL branch: branch type 'feat' differs from ticket type 'fix'")

    def test_two_type_labels_fail_and_say_so(self):
        self.assertEqual(
            self.branch_line(["type: feat", "type: fix"]),
            "FAIL branch: the ticket has more than one type label: 'type: feat', 'type: fix'",
        )

    def test_an_unknown_type_label_fails_without_falling_back(self):
        for label in ("type: bug", "type:feat", "type: feat ", "type: "):
            with self.subTest(label=label):
                self.assertIn(f"FAIL branch: unknown type label '{label}'", self.branch_line([label], "## Type\n\nfeat\n"))

    def test_a_command_in_a_label_is_escaped(self):
        line = self.branch_line(["type: ##[add-mask]x\n"])
        self.assertNotIn("##[", line)
        self.assertNotIn("\n", line)

    def test_labels_of_the_wrong_shape_are_ignored(self):
        issue = ticket(body="## Type\n\nfix\n")
        for labels in (None, "type: feat", [None, "type: feat", {"name": ["x"]}, {}]):
            with self.subTest(labels=labels):
                self.assertIn("PASS branch", lines(issue=issue | {"labels": labels}))


class TicketTypeModeTest(TempDirCase):
    """--ticket-type prints the type, as /keel:commit reads it."""

    def run_type(self, issue):
        """Run the mode on issue; return (exit code, stdout, stderr)."""
        path = self.write("ticket.json", issue if isinstance(issue, str) else json.dumps(issue))
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = check_pr.main(["--ticket-type", "--ticket-file", path])
        return code, out.getvalue(), err.getvalue()

    def write(self, name, text):
        """Write text to name in the temp folder; return its path."""
        path = self.tmp / name
        path.write_text(text, encoding="utf-8")
        return str(path)

    def test_the_label_type_is_printed(self):
        self.assertEqual(self.run_type({"labels": [{"name": "type: perf"}], "body": ""}), (0, "perf\n", ""))

    def test_the_type_section_is_the_fallback(self):
        self.assertEqual(self.run_type({"labels": [], "body": "## Type\n\nFix (CI)\n"}), (0, "fix\n", ""))

    def assert_refused(self, issue, want):
        """Assert that the mode exits with want, prints no type and explains itself in one line."""
        code, out, err = self.run_type(issue)
        self.assertEqual((code, out), (want, ""))
        self.assertEqual(len(err.splitlines()), 1, err)

    def test_no_usable_type_exits_1(self):
        for body, labels in (("", []), (None, []), ("## Type\n\n$(x)\n", []), ("## Type\n\n\ufb01x\n", []), ("", [{"name": "type: x"}])):
            with self.subTest(body=body, labels=labels):
                self.assert_refused({"body": body, "labels": labels}, 1)

    def test_a_file_that_holds_no_ticket_exits_2(self):
        for issue in ("", "not json", "null", [1], {}, {"message": "Not Found"}, {"body": ""}, {"labels": []}, {"body": 1, "labels": []}, {"body": "", "labels": None}):
            with self.subTest(issue=issue):
                self.assert_refused(issue, 2)

    def test_the_ticket_file_is_required(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            check_pr.main(["--ticket-type"])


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
        check.assert_called_once_with("fix: count once", ["ops"], False)

    def test_rejected_title_reports_no_prefix_comparison(self):
        with mock.patch.object(check_commit_title, "check_title", return_value=["title error: one"]):
            result = lines(title="feat: x", branch="fix/184-x")
        self.assertIn("FAIL title: title error: one", result)

    def test_title_with_a_type_outside_the_list_fails(self):
        result = lines(title="bugfix: count once", branch="fix/184-x")
        self.assertTrue(any(line.startswith("FAIL title:") for line in result), result)

    def test_grandfathered_branch_skips_prefix_equality(self):
        self.assertIn("PASS title", lines(title="chore: tidy ci", branch="old/ci-tidy"))

    def test_grandfathered_branch_of_the_form_skips_prefix_equality(self):
        result = lines(title="feat: add import", branch="fix/9-old-name")
        self.assertIn("PASS title", result)
        self.assertIn("PASS branch", result)
        self.assertIn("FAIL title: title type 'feat' differs from branch prefix 'fix'", lines(title="feat: add import", branch="fix/9-new-name"))

    def test_grandfathered_branch_still_checks_format_and_types(self):
        result = lines(title="old: tidy ci", branch="old/ci-tidy")
        self.assertTrue(any(line.startswith("FAIL title:") for line in result), result)
        result = lines(title="tidy ci", branch="old/ci-tidy")
        self.assertTrue(any(line.startswith("FAIL title:") for line in result), result)

    def test_branch_without_a_prefix_skips_prefix_equality(self):
        result = lines(title="fix: count once", branch="main")
        self.assertIn("PASS title", result)
        self.assertTrue(any(line.startswith("FAIL branch:") for line in result), result)

    def test_reuses_commit_title_module(self):
        tree = ast.parse((ROOT / "skills" / "pr-check" / "check_pr.py").read_text(encoding="utf-8"))
        imported = {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
        self.assertIn("check_commit_title", imported)
        patterns = [v for v in vars(check_pr).values() if isinstance(v, re.Pattern) and isinstance(v.pattern, str)]
        for title in ("fix: count once", "feat(ops)!: x", "chore: y"):
            for pattern in patterns:
                with self.subTest(title=title, pattern=pattern.pattern):
                    self.assertIsNone(pattern.fullmatch(title))
        with mock.patch.object(check_commit_title, "check_title", return_value=["title error: sentinel"]):
            self.assertIn("FAIL title: title error: sentinel", lines())

    def test_title_functions_use_no_regular_expression_but_the_branch_one(self):
        tree = ast.parse((ROOT / "skills" / "pr-check" / "check_pr.py").read_text(encoding="utf-8"))
        functions = [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name in ("title_type", "title_problems")]
        self.assertEqual(len(functions), 2)
        for function in functions:
            names = {n.id for n in ast.walk(function) if isinstance(n, ast.Name)}
            with self.subTest(function=function.name):
                self.assertNotIn("re", names)
                self.assertFalse({"TICKET_REF", "SLUG"} & names)


class SizeTest(unittest.TestCase):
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

    def test_product_globs_ignore_case(self):
        self.assertEqual(self.size({"SRC/A.RS": 501}), "FAIL size: 501 product lines, limit 500")

    def test_deleted_lines_not_counted(self):
        added = check_pr.parse_numstat("500\t900\tsrc/a.rs\0")
        self.assertEqual(added, {"src/a.rs": 500})
        self.assertEqual(self.size(added), "PASS size")

    def test_binary_file_is_marked_for_a_recount(self):
        self.assertEqual(check_pr.parse_numstat("-\t-\tsrc/logo.rs\0"), {"src/logo.rs": None})

    def test_line_count_reads_every_kind_of_line_break(self):
        for blob, count in ((b"", 0), (b"a", 1), (b"a\n", 1), (b"a\r\nb\rc\nd", 4), (b"\r\r\n\n", 3), (b"# \0\nx\n", 2)):
            with self.subTest(blob=blob):
                self.assertEqual(check_pr.line_count(blob), count)

    def test_path_with_a_tab_or_space_is_read_whole(self):
        self.assertEqual(check_pr.parse_numstat("3\t0\tsrc/a b\tc.rs\0"), {"src/a b\tc.rs": 3})

    def test_unconfigured_size_is_skipped(self):
        self.assertIn("SKIP size", lines(config=CONFIG, change=diff({"src/a.rs": 9999})))


class RulesOutputTest(unittest.TestCase):
    def rules(self, paths, rules):
        """Return the rules-alone line for a pull request that changes paths, rules among them."""
        result = lines(config=FULL, change=diff(paths=paths, rules=rules))
        return [line for line in result if "rules-alone" in line][0]

    def test_mixed_paths_fail_naming_both_groups(self):
        self.assertEqual(
            self.rules([".github/workflows/ci.yml", "src/a.rs"], [".github/workflows/ci.yml"]),
            "FAIL rules-alone: changed rules paths [.github/workflows/ci.yml] together with other paths [src/a.rs]",
        )

    def test_only_rules_paths_pass(self):
        self.assertEqual(self.rules([".github/workflows/ci.yml"], [".github/workflows/ci.yml"]), "PASS rules-alone")

    def test_no_rules_path_passes(self):
        self.assertEqual(self.rules(["src/a.rs", "README.md"], []), "PASS rules-alone")

    def test_no_change_passes(self):
        self.assertEqual(self.rules([], []), "PASS rules-alone")

    def test_control_characters_in_a_path_are_escaped(self):
        result = lines(config=FULL, change=diff(paths=[".github/a\nb.yml", "src/x\r.rs"], rules=[".github/a\nb.yml"]))
        self.assertIn(
            "FAIL rules-alone: changed rules paths [.github/a\\u000ab.yml] together with other paths [src/x\\u000d.rs]",
            result,
        )
        for line in result:
            self.assertEqual(line.splitlines(), [line])

    def test_runner_command_in_a_path_is_escaped(self):
        self.assertEqual(
            self.rules([".github/##[group]a.yml", "##[add-mask]x.md"], [".github/##[group]a.yml"]),
            "FAIL rules-alone: changed rules paths [.github/##\\u005bgroup]a.yml] "
            "together with other paths [##\\u005badd-mask]x.md]",
        )

    def test_path_lists_cut_at_20(self):
        rules = [f".github/r{n:02}" for n in range(25)]
        other = [f"src/o{n:02}" for n in range(21)]
        line = self.rules(rules + other, rules)
        self.assertIn(", .github/r19 (+5 more)] together with other paths [src/o00, ", line)
        self.assertTrue(line.endswith(", src/o19 (+1 more)]"), line)
        self.assertNotIn("r20", line)


class RunnerCommandTest(unittest.TestCase):
    """The runner reads `##[name]data` at any place in a line as a command."""

    def test_command_in_a_title_is_escaped(self):
        for title, shown in (
            ("##[add-mask]x: count once", "type '##\\u005badd-mask]x' is not allowed"),
            ("fix(##[add-mask]x): count once", "scope '##\\u005badd-mask]x' is not allowed"),
        ):
            with self.subTest(title=title):
                (line,) = [line for line in lines(title=title) if line.startswith("FAIL title")]
                self.assertIn(shown, line)
                self.assertNotIn("##[", line)

    def test_command_in_a_branch_or_ticket_type_is_escaped(self):
        for branch, body in (
            ("##[add-mask]x", "## Type\n\nfix\n"),
            ("##[add-mask]x/184-a", "## Type\n\nfix\n"),
            ("fix/184-##[add-mask]x", "## Type\n\nfix\n"),
            ("fix/184-a", "## Type\n\n##[add-mask]x\n"),
        ):
            with self.subTest(branch=branch, body=body):
                (line,) = [line for line in lines(branch=branch, issue=ticket(body=body)) if line.startswith("FAIL branch")]
                self.assertIn("##\\u005badd-mask]x", line)
                self.assertNotIn("##[", line)

    def test_no_run_of_hashes_leaves_a_command(self):
        for text in ("##[a]", "###[a]", "####[a]", "##[##[a]", "##[a]##[b]", "#\n#[a]", "##\x1b[a]"):
            with self.subTest(text=text):
                self.assertNotIn("##[", check_pr.escape(text))

    def test_other_hashes_and_brackets_stay_readable(self):
        for text in ("#12", "##", "#[a]", "[a]", "## [a]", "[#12]"):
            with self.subTest(text=text):
                self.assertEqual(check_pr.escape(text), text)


class OutputTest(TempDirCase):
    def setUp(self):
        super().setUp()
        self.repo, self.base = base_repo(self.tmp / "repo", config_toml())
        self.repo.put("src/a.rs", "a\nb\n")
        self.head = self.repo.commit("feat: code")

    def test_every_check_prints_one_line_and_all_pass_exits_0(self):
        self.assertEqual(self.check(self.repo, self.base, self.head), (0, ALL_PASS, ""))

    def test_all_checks_run_after_a_failure_and_exit_is_1(self):
        inputs = self.inputs(title="fix: x", body="Closes #5 and Part of #6", branch="bugfix/7-x")
        code, out, _ = self.check(self.repo, self.base, self.head, *inputs)
        self.assertEqual(code, 1)
        self.assertEqual(
            out.splitlines(),
            [
                "FAIL ticket-ref: found 2 ticket references",
                "FAIL branch: branch type 'bugfix' is not a commit type",
                "FAIL title: title type 'fix' differs from branch prefix 'bugfix'",
                "SKIP size",
                "PASS rules-alone",
            ],
        )

    def test_event_path_gives_title_body_and_branch(self):
        event = {"pull_request": {"title": "feat: add code", "body": "Closes #7", "head": {"ref": "feat/7-x"}}}
        flags = ["--event-path", self.write("event.json", json.dumps(event)),
                 "--ticket-file", self.write("ticket.json", json.dumps(ticket(7, body="## Type\n\nfeat\n")))]  # fmt: skip
        self.assertEqual(self.check(self.repo, self.base, self.head, *flags)[:2], (0, ALL_PASS))

    def test_event_with_no_body_counts_zero_references(self):
        event = {"pull_request": {"title": "feat: x", "body": None, "head": {"ref": "feat/7-x"}}}
        code, out, _ = self.check(self.repo, self.base, self.head, "--event-path", self.write("e.json", json.dumps(event)))
        self.assertEqual(code, 1)
        self.assertIn("FAIL ticket-ref: found 0 ticket references", out)

    def test_event_field_of_the_wrong_type_exits_2(self):
        event = {"pull_request": {"title": ["x"], "body": "Closes #7", "head": {"ref": "feat/7-x"}}}
        code, out, err = self.check(self.repo, self.base, self.head, "--event-path", self.write("e.json", json.dumps(event)))
        self.assertEqual((code, out), (2, ""))
        self.assertTrue(err.startswith("input error: "), err)

    def test_ticket_file_is_not_needed_when_there_is_no_single_reference(self):
        code, out, _ = self.check(self.repo, self.base, self.head, *self.inputs(body="no reference")[:6])
        self.assertEqual(code, 1)
        self.assertIn("FAIL ticket-ref: found 0 ticket references", out)

    def test_missing_ticket_file_fails_the_ticket_check(self):
        code, out, _ = self.check(self.repo, self.base, self.head, *self.inputs()[:6])
        self.assertEqual(code, 1)
        self.assertIn("FAIL ticket-ref: issue #7 could not be read", out)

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
        result = subprocess.run(
            [sys.executable, str(ROOT / "skills" / "pr-check" / "check_pr.py"), "--repo-dir", str(self.repo.path),
             "--base", self.base, "--head", self.head, *self.inputs()],
            capture_output=True, text=True, check=False, env=GIT_ENV,
        )  # fmt: skip
        self.assertEqual((result.returncode, result.stdout), (0, ALL_PASS))

    def test_config_flags_are_gone(self):
        for flag in (["--config", "x.toml"], ["--config-ref", "HEAD"]):
            with self.subTest(flag=flag), self.assertRaises(SystemExit) as caught:
                with contextlib.redirect_stderr(io.StringIO()):
                    check_pr.main(["--base", self.base, "--head", self.head, *flag, *self.inputs()])
            self.assertEqual(caught.exception.code, 2)

    def test_input_over_cap_exits_2(self):
        event = {"pull_request": {"title": "x", "body": "", "head": {"ref": "x"}}}
        cases = {
            "title": self.inputs(title="feat: " + "x" * 251),
            "body": self.inputs(body="Closes #7 " + "x" * 65536),
            "branch": self.inputs(branch="feat/7-" + "x" * 249),
            "ticket": self.inputs()[:6] + ["--ticket-file", self.write("big.json", " " * (1 << 20) + "{}")],
            "event": ["--event-path", self.write("big-event.json", json.dumps(event) + " " * (25 << 20))],
        }
        for name, flags in cases.items():
            with self.subTest(cap=name):
                code, out, err = self.check(self.repo, self.base, self.head, *flags)
                self.assertEqual((code, out), (2, ""), err)
                self.assertTrue(err.startswith("input error: "), err)

    def test_inputs_at_the_cap_are_read(self):
        flags = self.inputs(title="feat: " + "x" * 250, branch="feat/7-" + "x" * 248)
        code, _, err = self.check(self.repo, self.base, self.head, *flags)
        self.assertNotEqual(code, 2, err)

    def test_revision_starting_with_dash_exits_2(self):
        for flags in (["--base=--upload-pack=x", "--head", self.head], ["--base", self.base, "--head=-x"]):
            with self.subTest(flags=flags):
                code, out, err = self.run_main("--repo-dir", str(self.repo.path), *flags, *self.inputs())
                self.assertEqual((code, out), (2, ""))
                self.assertTrue(err.startswith("input error: "), err)

    def test_git_stderr_is_escaped(self):
        code, out, err = self.check(self.repo, "nosuch\x1b[31m", self.head)
        self.assertEqual((code, out), (2, ""))
        self.assertNotIn("\x1b", err)
        self.assertIn("\\u001b", err)
        self.assertEqual(err.count("\n"), 1)

    def test_runner_command_in_an_error_line_is_escaped(self):
        repo, base = base_repo(self.tmp / "other", config_toml() + '"##[add-mask]x" = 1\n')
        not_utf8 = self.tmp / "event"
        not_utf8.write_bytes(b"##[add-mask]x \xff")
        cases = {
            "input error: '": self.check(self.repo, "##[add-mask]x", self.head),
            "input error: UnicodeDecodeError": self.run_main("--ticket-number", "--body-file", str(not_utf8)),
            "config error: ": self.check(repo, base, base),
        }
        for start, (code, out, err) in cases.items():
            with self.subTest(start=start):
                self.assertEqual((code, out), (2, ""), err)
                self.assertTrue(err.startswith(start), err)
                self.assertIn("##\\u005badd-mask]x", err)
                self.assertNotIn("##[", err)


class ConfigSourceTest(TempDirCase):
    def test_config_read_from_base_not_head(self):
        """The head adds an owner and raises the limit; the base rules still apply."""
        repo, base = base_repo(self.tmp / "repo", config_toml(size=500))
        repo.put(".claude/keel.toml", config_toml(size=9999, owners=("acme", "stranger")))
        repo.put("src/a.rs", "line\n" * 600)
        head = repo.commit("head")
        code, out, err = self.check(repo, base, head, *self.inputs(issue=ticket(7, author="stranger", body="## Type\n\nfeat\n")))
        self.assertEqual(code, 1, err)
        self.assertIn("FAIL ticket-ref: issue #7 is written by 'stranger', not an owner", out)
        self.assertIn("FAIL size: 600 product lines, limit 500", out)

    def test_working_tree_config_is_never_read(self):
        repo, base = base_repo(self.tmp / "repo", config_toml(size=500))
        (repo.path / ".claude").mkdir()
        (repo.path / ".claude" / "keel.toml").write_text(config_toml(owners=("stranger",)), encoding="utf-8")
        repo.put("src/a.rs", "a\nb\n")
        head = repo.commit("head")
        self.assertEqual(self.check(repo, base, head)[:2], (0, ALL_PASS.replace("SKIP size", "PASS size")))

    def test_invalid_config_at_the_base_exits_2(self):
        repo, base = base_repo(self.tmp / "repo", config_toml() + "\n[\n")
        code, out, err = self.check(repo, base, base)
        self.assertEqual((code, out), (2, ""))
        self.assertTrue(err.startswith(f"config error: {base}:.claude/keel.toml: invalid TOML"), err)

    def test_config_at_the_base_that_is_not_utf8_exits_2(self):
        repo, _ = base_repo(self.tmp / "repo", config_toml())
        data = (config_toml() + "# caf\xe9\n").encode("latin-1")
        blob = subprocess.run(["git", "-C", str(repo.path), "hash-object", "-w", "--stdin"], input=data, capture_output=True, check=True, env=GIT_ENV)
        repo.git("update-index", "--cacheinfo", f"100644,{blob.stdout.decode().strip()},.claude/keel.toml")
        base = repo.commit("latin-1 config")
        code, out, err = self.check(repo, base, base)
        self.assertEqual((code, out), (2, ""))
        self.assertTrue(err.startswith(f"config error: {base}:.claude/keel.toml: invalid TOML: 'utf-8' codec can't decode"), err)

    def test_missing_config_at_the_base_exits_2(self):
        repo = GitRepo(self.tmp / "repo")
        repo.put("src/a.rs", "a\n")
        base = repo.commit("base")
        code, out, err = self.check(repo, base, base)
        self.assertEqual((code, out), (2, ""))
        self.assertEqual(err, f"config error: {MISSING_CONFIG.format(base=base)}\n")

    def test_base_that_predates_keel_says_to_update_the_branch(self):
        """A pull request opened before adoption: its recorded base has no config, the base branch now does."""
        repo = GitRepo(self.tmp / "repo")
        repo.put("src/a.rs", "a\n")
        old_base = repo.commit("before adoption")
        repo.put("src/b.rs", "b\n")
        head = repo.commit("open pull request")
        repo.start(old_base)
        repo.put(".claude/keel.toml", config_toml())
        repo.commit("adopt Keel")
        inputs = self.inputs(title="Add import", body="", branch="old/ci-tidy")
        code, out, err = self.check(repo, old_base, head, *inputs)
        self.assertEqual((code, out), (2, ""))
        self.assertEqual(err, f"config error: {MISSING_CONFIG.format(base=old_base)}\n")

    def test_config_added_by_the_head_is_not_read_when_the_base_has_none(self):
        repo = GitRepo(self.tmp / "repo")
        repo.put("src/a.rs", "a\n")
        base = repo.commit("base")
        repo.put(".claude/keel.toml", config_toml(owners=("stranger",)))
        head = repo.commit("head")
        code, out, err = self.check(repo, base, head)
        self.assertEqual((code, out), (2, ""))
        self.assertEqual(err, f"config error: {MISSING_CONFIG.format(base=base)}\n")

    def test_unreadable_base_config_keeps_the_git_error(self):
        repo, base = base_repo(self.tmp / "repo", config_toml())
        with mock.patch.object(keel_config, "git_bytes", side_effect=keel_config.ChangeError("git show failed: boom")):
            with self.assertRaisesRegex(keel_config.ConfigError, rf"^{base}:\.claude/keel\.toml: cannot read: git show failed: boom$"):
                check_pr.read_config(repo.path, base)

    def test_old_harness_key_is_refused(self):
        repo, base = base_repo(self.tmp / "repo", config_toml() + '\n[paths]\nharness = ["CLAUDE.md"]\n')
        code, out, err = self.check(repo, base, base)
        self.assertEqual((code, out), (2, ""))
        self.assertIn("paths.harness: unknown key", err)


class SizeFromGitTest(TempDirCase):
    def test_numstat_from_real_git_repo(self):
        repo, base = base_repo(self.tmp / "repo", config_toml(size=500), {"src/gone.rs": "gone\n" * 1000})
        repo.put("src/a.rs", "line\n" * 600)
        repo.drop("src/gone.rs")
        head = repo.commit("head")
        code, out, _ = self.check(repo, base, head)
        self.assertEqual(code, 1)
        self.assertIn("FAIL size: 600 product lines, limit 500", out)

    def test_renamed_file_counts_in_full(self):
        repo, base = base_repo(self.tmp / "repo", config_toml(size=50), {"src/old.rs": "old\n" * 100})
        repo.drop("src/old.rs")
        repo.put("src/new.rs", "old\n" * 100)
        head = repo.commit("move")
        self.assertIn("FAIL size: 100 product lines, limit 50", self.check(repo, base, head)[1])

    def test_attributes_never_zero_the_count(self):
        repo, base = base_repo(self.tmp / "repo", config_toml(size=40))
        repo.put(".gitattributes", "*.rs -diff\n")
        repo.put("src/b.rs", "line\n" * 50)
        head = repo.commit("head")
        (repo.path / ".gitattributes").write_text("*.rs -diff\n", encoding="utf-8")
        self.assertIn("FAIL size: 50 product lines, limit 40", self.check(repo, base, head)[1])


    def size_line(self, files, limit=10):
        """Return the size line of a pull request that adds files ({path: text}) under a limit."""
        repo, base = base_repo(self.tmp / "repo", config_toml(size=limit))
        for name, text in files.items():
            repo.put(name, text)
        head = repo.commit("head")
        return [line for line in self.check(repo, base, head)[1].splitlines() if " size" in line][0]

    def test_a_nul_byte_never_hides_a_product_file(self):
        self.assertEqual(self.size_line({"src/b.py": "# \0\n" + "x=1\n" * 500}), "FAIL size: 501 product lines, limit 10")

    def test_bare_carriage_returns_count_as_line_breaks(self):
        self.assertEqual(self.size_line({"src/b.py": "x=1\r" * 500}), "FAIL size: 500 product lines, limit 10")

    def test_crlf_lines_count_once_each(self):
        self.assertEqual(self.size_line({"src/b.py": "x=1\r\n" * 20}), "FAIL size: 20 product lines, limit 10")

    def test_a_binary_file_outside_the_product_paths_counts_nothing(self):
        self.assertEqual(self.size_line({"assets/logo.png": "\0\n" * 50}), "PASS size")


class RulesBypassTest(TempDirCase):
    """Each way a rules change could ride beside code, judged end to end on a real repository."""

    def linked_repo(self, link, target, rules=(".claude/",)):
        """Return (repo, base) where base holds tools/x.md and the link at link pointing at target."""
        repo, base = base_repo(self.tmp / "repo", config_toml(rules=rules), {"tools/x.md": "x\n", "src/a.rs": "a\n"})
        repo.link(link, target)
        return repo, repo.commit("link")

    def edit_beside_code(self, repo, path="tools/x.md"):
        """Commit an edit of path beside a code change; return the head."""
        repo.put(path, "y\n")
        repo.put("src/a.rs", "a\nb\n")
        return repo.commit("head")

    def test_target_of_a_base_link_in_a_rules_path_is_rules(self):
        repo, base = self.linked_repo(".claude/skills", "../tools")
        self.assertEqual(
            self.rules_line(repo, base, self.edit_beside_code(repo)),
            "FAIL rules-alone: changed rules paths [tools/x.md] together with other paths [src/a.rs]",
        )

    def test_file_target_covers_that_file_only(self):
        repo, base = self.linked_repo(".claude/rules.md", "../tools/x.md")
        self.assertTrue(self.rules_line(repo, base, self.edit_beside_code(repo)).startswith("FAIL rules-alone: changed rules paths [tools/x.md]"))
        repo.start(base)
        self.assertEqual(self.rules_line(repo, base, self.edit_beside_code(repo, "tools/x.md.bak")), "PASS rules-alone")

    def test_target_of_a_link_outside_the_rules_paths_is_not_rules(self):
        repo, base = self.linked_repo("docs/skills", "../tools")
        self.assertEqual(self.rules_line(repo, base, self.edit_beside_code(repo)), "PASS rules-alone")

    def test_link_whose_reading_depends_on_the_checkout_stops_the_check(self):
        climbs = "climbs above the repository"
        outside = "reaches a symbolic link target that is absolute or holds a NUL byte"
        cases = (("../../tools", climbs), ("../repo1/tools/x.md", climbs), ("/etc/tools", outside), ("tools\0junk", outside))
        for number, (target, reason) in enumerate(cases):
            with self.subTest(target=target):
                repo, _ = base_repo(self.tmp / f"repo{number}", config_toml(rules=["CLAUDE.md"]), {"tools/x.md": "x\n", "src/a.rs": "a\n"})
                repo.link("CLAUDE.md", target)
                base = repo.commit("link")
                code, out, err = self.check(repo, base, self.edit_beside_code(repo))
                self.assertEqual((code, out), (2, ""))
                self.assertEqual(err, f"input error: CLAUDE.md {reason}, so what it reads cannot be judged\n")

    def test_pull_request_that_removes_a_link_whose_reading_depends_on_the_checkout_is_a_rules_change(self):
        for number, target in enumerate(("../../tools", "../repo0/tools/x.md", "/etc/tools", "tools\0junk")):
            with self.subTest(target=target):
                repo, _ = base_repo(self.tmp / f"repo{number}", config_toml(rules=["CLAUDE.md"]), {"tools/x.md": "x\n", "src/a.rs": "a\n"})
                repo.link("CLAUDE.md", target)
                base = repo.commit("link")
                repo.drop("CLAUDE.md")
                self.assertEqual(self.rules_line(repo, base, repo.commit("remove")), "PASS rules-alone")
                repo.start(base)
                repo.link("CLAUDE.md", "tools/x.md")
                self.assertEqual(self.rules_line(repo, base, repo.commit("make relative")), "PASS rules-alone")
                repo.start(base)
                repo.drop("CLAUDE.md")
                self.assertEqual(
                    self.rules_line(repo, base, self.edit_beside_code(repo)),
                    "FAIL rules-alone: changed rules paths [CLAUDE.md] together with other paths [src/a.rs, tools/x.md]",
                )

    def test_base_link_that_passes_a_removed_absolute_link_is_still_judged(self):
        repo, _ = base_repo(self.tmp / "repo", config_toml(rules=["CLAUDE.md"]), {"src/a.rs": "a\n"})
        repo.link("etc", "/etc")
        repo.link("CLAUDE.md", "etc/rules.md")
        base = repo.commit("links")
        repo.drop("etc")
        self.assertEqual(self.rules_line(repo, base, repo.commit("remove")), "PASS rules-alone")

    def test_absolute_link_still_present_stops_the_check(self):
        repo, _ = base_repo(self.tmp / "repo", config_toml(rules=["CLAUDE.md"]), {"src/a.rs": "a\n"})
        repo.link("bin/python", "/usr/bin/python3")
        base = repo.commit("link")
        code, out, err = self.check(repo, base, self.edit_beside_code(repo, "src/b.rs"))
        self.assertEqual((code, out), (2, ""))
        self.assertEqual(err, "input error: bin/python reaches a symbolic link target that is absolute or holds a NUL byte, so what it reads cannot be judged\n")

    def test_absolute_link_the_base_branch_added_since_the_head_branched_stops_the_check(self):
        repo, fork = base_repo(self.tmp / "repo", config_toml(rules=["CLAUDE.md"]), {"src/a.rs": "a\n"})
        head = self.edit_beside_code(repo, "src/b.rs")
        repo.start(fork)
        repo.link("bin/python", "/usr/bin/python3")
        base = repo.commit("link")
        code, out, err = self.check(repo, base, head)
        self.assertEqual((code, out), (2, ""))
        self.assertRegex(err, r"^input error: bin/python reaches a symbolic link target that is absolute")

    def test_link_in_the_head_whose_reading_depends_on_the_checkout_stops_the_check(self):
        repo, base = base_repo(self.tmp / "repo", config_toml(rules=["rules/**"]), {"src/x.md": "x\n", "src/a.rs": "a\n"})
        repo.link("rules", "../repo/src")
        code, out, err = self.check(repo, base, repo.commit("link alone"))
        self.assertEqual((code, out), (2, ""))
        self.assertRegex(err, r"^input error: rules climbs above the repository")

    def test_link_that_is_the_rules_folder_makes_its_target_rules(self):
        for rule in ("docs/decisions/", "docs/decisions/**"):
            with self.subTest(rule=rule):
                repo, base = self.linked_repo("docs/decisions", "../tools", rules=[rule])
                self.assertEqual(
                    self.rules_line(repo, base, self.edit_beside_code(repo)),
                    "FAIL rules-alone: changed rules paths [tools/x.md] together with other paths [src/a.rs]",
                )

    def test_link_on_part_of_a_rules_glob_makes_its_target_rules(self):
        repo, base = base_repo(self.tmp / "repo", config_toml(rules=["docs/rules/**"]), {"real/rules/x.md": "x\n", "src/a.rs": "a\n"})
        repo.link("docs", "real")
        base = repo.commit("link")
        self.assertEqual(
            self.rules_line(repo, base, self.edit_beside_code(repo, "real/rules/x.md")),
            "FAIL rules-alone: changed rules paths [real/rules/x.md] together with other paths [src/a.rs]",
        )

    def test_chain_of_links_makes_its_end_rules(self):
        repo, base = base_repo(self.tmp / "repo", config_toml(rules=["CLAUDE.md"]), {"AGENTS.md": "x\n", "src/a.rs": "a\n"})
        repo.link("CLAUDE.md", "a")
        repo.link("a", "AGENTS.md")
        base = repo.commit("links")
        self.assertEqual(
            self.rules_line(repo, base, self.edit_beside_code(repo, "AGENTS.md")),
            "FAIL rules-alone: changed rules paths [AGENTS.md] together with other paths [src/a.rs]",
        )

    def test_link_on_the_config_folder_makes_the_live_config_rules(self):
        repo = GitRepo(self.tmp / "repo")
        repo.put("cfg/keel.toml", config_toml())
        repo.put("src/a.rs", "a\n")
        repo.link(".claude", "cfg")
        base = repo.commit("base")
        head = self.edit_beside_code(repo, "cfg/keel.toml")
        self.assertEqual(keel_config.rules_paths(repo.path, base, head, {}), ["cfg/keel.toml"])

    def test_link_differing_from_a_real_folder_only_by_case_never_hides_a_landing(self):
        repo = GitRepo(self.tmp / "repo")
        repo.put(".claude/keel.toml", config_toml())
        repo.link(".claude/settings.json", "../cfg/settings.json")
        repo.link(".CLAUDE", "other")
        repo.put("cfg/settings.json", "{}\n")
        repo.put("other/settings.json", "{}\n")
        repo.put("src/a.rs", "a\n")
        base = repo.commit("base")
        head = self.edit_beside_code(repo, "cfg/settings.json")
        self.assertEqual(keel_config.rules_paths(repo.path, base, head, {"paths": {"rules": [".claude/**"]}}), ["cfg/settings.json"])

    def test_links_differing_only_by_case_are_both_followed(self):
        repo, base = base_repo(self.tmp / "repo", config_toml(rules=["docs/**"]), {"one/x.md": "x\n", "two/x.md": "x\n", "src/a.rs": "a\n"})
        repo.link("Docs", "one")
        repo.link("docs", "two")
        base = repo.commit("links")
        for path in ("one/x.md", "two/x.md"):
            with self.subTest(path=path):
                repo.start(base)
                self.assertEqual(
                    self.rules_line(repo, base, self.edit_beside_code(repo, path)),
                    f"FAIL rules-alone: changed rules paths [{path}] together with other paths [src/a.rs]",
                )

    def test_real_folder_differing_from_a_link_only_by_case_is_a_landing(self):
        repo, base = base_repo(self.tmp / "repo", config_toml(rules=["docs/**"]), {"foo/x.md": "x\n", "other/y.md": "y\n", "src/a.rs": "a\n"})
        repo.link("docs/rules", "../FOO")
        repo.link("FOO", "other")
        base = repo.commit("links")
        self.assertEqual(
            self.rules_line(repo, base, self.edit_beside_code(repo, "foo/x.md")),
            "FAIL rules-alone: changed rules paths [foo/x.md] together with other paths [src/a.rs]",
        )

    def test_name_with_too_many_segments_fails_closed(self):
        repo, base = self.linked_repo(".claude/deep", "x/../" * 6000 + "tools")
        code, out, err = self.check(repo, base, self.edit_beside_code(repo))
        self.assertEqual((code, out), (2, ""))
        self.assertRegex(err, r"^input error: more than 256 segments ")

    def test_name_with_too_many_steps_fails_closed(self):
        repo, base = base_repo(self.tmp / "repo", config_toml(rules=["CLAUDE.md"]), {"tools/x.md": "x\n", "src/a.rs": "a\n"})
        repo.link("x", "x/x/../../x/x/x")
        repo.link("X", "x/x/../../x/x/x")
        base = repo.commit("links")
        code, out, err = self.check(repo, base, self.edit_beside_code(repo))
        self.assertEqual((code, out), (2, ""))
        self.assertRegex(err, r"^input error: more than 10240 steps ")

    def test_case_variant_links_past_the_name_limit_fail_closed(self):
        repo, base = base_repo(self.tmp / "repo", config_toml(rules=["docs/**"]))
        for number in range(257):
            name = "".join(c.upper() if number >> i & 1 else c for i, c in enumerate("linkfolder"))
            repo.link(name, f"t{number}")
        base = repo.commit("links")
        code, out, err = self.check(repo, base, self.edit_beside_code(repo))
        self.assertEqual((code, out), (2, ""))
        self.assertRegex(err, r"^input error: more than 256 ")

    def test_cycle_of_links_is_safe(self):
        repo, base = base_repo(self.tmp / "repo", config_toml(rules=["CLAUDE.md", "docs/**"]), {"tools/x.md": "x\n", "src/a.rs": "a\n"})
        repo.link("CLAUDE.md", "b")
        repo.link("b", "CLAUDE.md")
        base = repo.commit("links")
        self.assertEqual(self.rules_line(repo, base, self.edit_beside_code(repo)), "PASS rules-alone")

    def test_link_to_its_own_folder_fails_closed(self):
        repo, base = self.linked_repo("loop", ".", rules=["CLAUDE.md"])
        code, out, err = self.check(repo, base, self.edit_beside_code(repo))
        self.assertEqual((code, out), (2, ""))
        self.assertEqual(len(err.splitlines()), 1)
        self.assertRegex(err, r"^input error: more than 256 names read \S+ through symbolic links")

    def test_rules_glob_ignores_case(self):
        repo, base = base_repo(self.tmp / "repo", config_toml(rules=["CLAUDE.md"]), {"CLAUDE.md": "x\n", "src/a.rs": "a\n"})
        repo.put("claude.md", "y\n")
        repo.put("src/a.rs", "a\nb\n")
        head = repo.commit("head")
        self.assertEqual(
            self.rules_line(repo, base, head),
            "FAIL rules-alone: changed rules paths [claude.md] together with other paths [src/a.rs]",
        )

    def test_config_file_in_another_case_is_rules(self):
        repo, base = base_repo(self.tmp / "repo", config_toml())
        repo.put(".Claude/Keel.toml", "x\n")
        repo.put("src/a.rs", "a\nb\n")
        head = repo.commit("head")
        self.assertTrue(self.rules_line(repo, base, head).startswith("FAIL rules-alone: changed rules paths [.Claude/Keel.toml]"))

    def test_config_file_is_always_rules(self):
        repo, base = base_repo(self.tmp / "repo", config_toml())
        repo.put(".claude/keel.toml", config_toml() + "\n")
        repo.put("src/a.rs", "a\nb\n")
        head = repo.commit("head")
        self.assertEqual(
            self.rules_line(repo, base, head),
            "FAIL rules-alone: changed rules paths [.claude/keel.toml] together with other paths [src/a.rs]",
        )

    def test_symlink_added_is_rules(self):
        repo, base = base_repo(self.tmp / "repo", config_toml(rules=["CLAUDE.md"]), {"CLAUDE.md": "x\n", "src/a.rs": "a\n"})
        repo.link("docs/guide.md", "../CLAUDE.md")
        repo.put("src/a.rs", "a\nb\n")
        head = repo.commit("head")
        self.assertEqual(
            self.rules_line(repo, base, head),
            "FAIL rules-alone: changed rules paths [docs/guide.md] together with other paths [src/a.rs]",
        )

    def test_symlink_removed_is_rules(self):
        repo, base = base_repo(self.tmp / "repo", config_toml())
        repo.link("docs/guide.md", "../README.md")
        base = repo.commit("link")
        repo.drop("docs/guide.md")
        repo.put("src/a.rs", "a\nb\n")
        head = repo.commit("head")
        self.assertTrue(self.rules_line(repo, base, head).startswith("FAIL rules-alone: changed rules paths [docs/guide.md]"))

    def test_symlink_alone_passes(self):
        repo, base = base_repo(self.tmp / "repo", config_toml())
        repo.link("docs/guide.md", "../README.md")
        head = repo.commit("head")
        self.assertEqual(self.rules_line(repo, base, head), "PASS rules-alone")

    def test_submodule_is_rules(self):
        repo, base = base_repo(self.tmp / "repo", config_toml())
        repo.gitlink("vendor/lib", base)
        repo.put("src/a.rs", "a\nb\n")
        head = repo.commit("head")
        self.assertIn("160000", repo.git("ls-tree", "-r", head))
        self.assertEqual(
            self.rules_line(repo, base, head),
            "FAIL rules-alone: changed rules paths [vendor/lib] together with other paths [src/a.rs]",
        )

    def test_gitmodules_is_rules(self):
        repo, base = base_repo(self.tmp / "repo", config_toml())
        repo.put(".gitmodules", '[submodule "lib"]\n\tpath = vendor/lib\n\turl = https://example.com/lib\n')
        repo.put("src/a.rs", "a\nb\n")
        head = repo.commit("head")
        self.assertTrue(self.rules_line(repo, base, head).startswith("FAIL rules-alone: changed rules paths [.gitmodules]"))

    def test_criss_cross_rules_revert_beside_code_fails(self):
        repo, main, head = t3_repo(self.tmp / "repo", config_toml(rules=["CLAUDE.md"]))
        self.assertEqual(len(repo.git("merge-base", "--all", main, head).split()), 2)
        self.assertEqual(
            self.rules_line(repo, main, head),
            "FAIL rules-alone: changed rules paths [CLAUDE.md] together with other paths [src/a.rs]",
        )

    def test_criss_cross_inverse_order_fails(self):
        repo, main, head = t3_repo(self.tmp / "repo", config_toml(rules=["CLAUDE.md"]), inverse=True)
        self.assertEqual(
            self.rules_line(repo, main, head),
            "FAIL rules-alone: changed rules paths [CLAUDE.md] together with other paths [src/a.rs]",
        )

    def test_single_merge_base_code_only_passes(self):
        repo, base = base_repo(self.tmp / "repo", config_toml(rules=["CLAUDE.md"]), {"CLAUDE.md": "x\n", "src/a.rs": "a\n"})
        repo.put("src/a.rs", "a\nb\n")
        head = repo.commit("head")
        repo.start(base)
        repo.put("src/d.rs", "d\n")
        main = repo.commit("main moves on")
        self.assertEqual(self.rules_line(repo, main, head), "PASS rules-alone")

    def test_base_rename_into_rules_path_fails(self):
        hooks = "".join(f"step {n}\n" for n in range(40))
        repo, base = base_repo(self.tmp / "repo", config_toml(rules=[".claude/"]), {"src/hooks.sh": hooks, "src/a.rs": "a\n"})
        repo.put("src/hooks.sh", hooks + "exit 0\n")
        repo.put("src/a.rs", "a\nb\n")
        head = repo.commit("pull request edits the hooks beside code")
        repo.start(base)
        repo.drop("src/hooks.sh")
        repo.put(".claude/hooks.sh", hooks)
        main = repo.commit("main moves the hooks into a rules path")
        self.assertEqual(
            self.rules_line(repo, main, head),
            "FAIL rules-alone: changed rules paths [.claude/hooks.sh] together with other paths [src/a.rs]",
        )

    def test_conflict_exits_2(self):
        repo, base = base_repo(self.tmp / "repo", config_toml())
        repo.put("src/a.rs", "head\n")
        head = repo.commit("head")
        repo.start(base)
        repo.put("src/a.rs", "main\n")
        main = repo.commit("main")
        code, out, err = self.check(repo, main, head)
        self.assertEqual((code, out), (2, ""))
        self.assertEqual(err, "input error: head does not merge cleanly into base: merge or rebase\n")

    def test_unrelated_histories_exit_2(self):
        repo, base = base_repo(self.tmp / "repo", config_toml())
        repo.git("read-tree", "--empty")
        repo.tip = None
        repo.put("src/z.rs", "z\n")
        other = repo.commit("unrelated")
        code, out, err = self.check(repo, base, other)
        self.assertEqual((code, out), (2, ""))
        self.assertIn("unrelated histories", err)


class RulesPathsContractTest(TempDirCase):
    """keel_config.rules_paths is the one answer to which changed paths are rules paths."""

    def test_returns_the_rules_paths_the_squash_lands(self):
        repo, main, head = t3_repo(self.tmp / "repo", config_toml(rules=["CLAUDE.md"]))
        config = {"project": {"owners": ["acme"]}, "paths": {"rules": ["CLAUDE.md"]}}
        self.assertEqual(keel_config.rules_paths(str(repo.path), main, head, config), ["CLAUDE.md"])

    def test_unsafe_or_unmergeable_input_raises_change_error(self):
        repo, base = base_repo(self.tmp / "repo", config_toml())
        repo.put("src/a.rs", "head\n")
        head = repo.commit("head")
        repo.start(base)
        repo.put("src/a.rs", "main\n")
        main = repo.commit("main")
        for revs in (("--upload-pack=x", head), (main, "-x"), (main, ""), ("nosuch", head), (main, head), (main, "a\0b")):
            with self.subTest(revs=revs), self.assertRaises(keel_config.ChangeError):
                keel_config.rules_paths(str(repo.path), *revs, {"project": {"owners": ["acme"]}})


if __name__ == "__main__":
    unittest.main()
