"""Tests for shared/check_commit_title.py."""

import io
import subprocess
import sys
import tempfile
import unicodedata
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

SHARED = Path(__file__).resolve().parent.parent / "shared"
sys.path.insert(0, str(SHARED))

import check_commit_title  # noqa: E402
import keel_config  # noqa: E402


def write_config(root, scopes=()):
    claude = Path(root) / ".claude"
    claude.mkdir(exist_ok=True)
    listing = lambda items: ", ".join(f'"{item}"' for item in items)
    (claude / "keel.toml").write_text(
        'version = 1\n[project]\nowners = ["acme"]\n'
        f"[commits]\nscopes = [{listing(scopes)}]\n"
    )


class CliCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = self.tmp.name
        write_config(self.root)

    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = check_commit_title.main(["--project-dir", self.root, *args])
        return code, out.getvalue(), err.getvalue()

    def title(self, title, *flags):
        return self.run_cli("--title", title, *flags)

    def message(self, text):
        path = Path(self.root) / "MSG"
        path.write_text(text)
        return self.run_cli("--message-file", str(path))

    def assert_fails(self, result, fragment):
        code, _, err = result
        self.assertEqual(code, 1, err)
        self.assertIn(fragment, err)


class TitleTest(CliCase):
    def test_accepts_plain_title(self):
        self.assertEqual(self.title("feat: add ticket checker")[0], 0)

    def test_rejects_unknown_type(self):
        self.assert_fails(
            self.title("wip: stuff"),
            "title error: type 'wip' is not allowed; allowed types: feat, fix, docs, refactor, test, perf, chore",
        )

    def test_scope_rejected_when_none_configured(self):
        self.assert_fails(
            self.title("feat(core): add x"),
            "title error: scope 'core' is not allowed; no scopes are configured",
        )

    def test_scope_accepted_when_listed(self):
        write_config(self.root, scopes=["core"])
        self.assertEqual(self.title("feat(core): add x")[0], 0)

    def test_unlisted_scope_rejected(self):
        write_config(self.root, scopes=["core", "cli"])
        self.assert_fails(
            self.title("feat(ui): add x"),
            "title error: scope 'ui' is not allowed; allowed scopes: core, cli",
        )

    def test_type_is_case_sensitive(self):
        self.assert_fails(self.title("Feat: x"), "type 'Feat' is not allowed")

    def test_space_required_after_colon(self):
        self.assert_fails(self.title("feat:x"), "a space is required after the colon")

    def test_one_space_after_colon_required(self):
        for title in ("feat:  x", "feat: \tx"):
            with self.subTest(title=title):
                self.assert_fails(self.title(title), "use exactly one space after the colon")

    def test_empty_description_rejected(self):
        self.assert_fails(self.title("feat: "), "the description is empty")

    def test_leading_space_rejected(self):
        self.assert_fails(self.title(" feat: x"), "leading or trailing space")

    def test_trailing_space_rejected(self):
        self.assert_fails(self.title("feat: x "), "leading or trailing space")

    def test_multiline_title_rejected(self):
        self.assert_fails(self.title("feat: x\nmore"), "the title must be one line")

    def test_errors_never_print_a_raw_control_character(self):
        for title in ("fe\x1b[2Jat: x", "feat(a\x1b]0;x\x07): y", "feat(\u2028): y"):
            with self.subTest(title=repr(title)):
                code, out, err = self.title(title)
                self.assertEqual(code, 1, err)
                shown = out + err
                self.assertFalse(
                    [char for char in shown if char != "\n" and unicodedata.category(char) in ("Cc", "Zl", "Zp")],
                    repr(shown),
                )

    def test_allowed_scopes_from_the_config_never_print_a_raw_control_character(self):
        write_config(self.root, scopes=["a\\u001b]0;x\\u0007", "b"])
        code, out, err = self.title("feat(zz): y")
        self.assertEqual(code, 1, err)
        self.assertIn("allowed scopes: a<U+001B>]0;x<U+0007>, b", err)
        self.assertFalse([char for char in out + err if char != "\n" and unicodedata.category(char) == "Cc"])

    def test_control_characters_and_line_separators_rejected(self):
        for char, name in [
            ("\t", "U+0009"),
            ("\x0b", "U+000B"),
            ("\x0c", "U+000C"),
            ("\x1b", "U+001B"),
            ("\x7f", "U+007F"),
            ("\x85", "U+0085"),
            ("\u2028", "U+2028"),
            ("\u2029", "U+2029"),
        ]:
            with self.subTest(char=name):
                code, _, err = self.title(f"feat: a{char}b")
                self.assertEqual(code, 1, err)
                self.assertIn(
                    f"title error: the title must not contain control characters or line separators: {name}", err
                )
                self.assertNotIn(char, err)

    def test_shell_special_characters_rejected(self):
        for char in ("`", "$", '"', "\\"):
            with self.subTest(char=char):
                self.assert_fails(
                    self.title(f"fix: handle {char}None{char} in parser"),
                    "title error: the title must not contain ` $ \" or \\",
                )

    def test_title_without_colon_rejected(self):
        self.assert_fails(self.title("add a thing"), "expected '<type>(<scope>)!: <description>'")

    def test_accepts_breaking_marker(self):
        write_config(self.root, scopes=["core"])
        self.assertEqual(self.title("feat!: drop the old flag")[0], 0)
        self.assertEqual(self.title("feat(core)!: drop the old flag")[0], 0)

    def test_suffix_rejected_without_squash(self):
        self.assert_fails(
            self.title("fix: count once (#184)"),
            "title error: the (#n) suffix is only allowed on squash titles",
        )

    def test_suffix_allowed_with_squash(self):
        self.assertEqual(self.title("fix: count once (#184)", "--squash")[0], 0)
        self.assertEqual(self.title("fix: count once", "--squash")[0], 0)

    def test_function_returns_error_list(self):
        check = check_commit_title.check_title
        self.assertEqual(check("feat: x", [], False), [])
        errors = check("wip: x", [], False)
        self.assertIsInstance(errors, list)
        self.assertEqual(len(errors), 1)
        self.assertTrue(errors[0].startswith("title error: "))

    def test_invalid_config_exits_2(self):
        (Path(self.root) / ".claude" / "keel.toml").unlink()
        with self.assertRaises(keel_config.ConfigError) as caught:
            keel_config.load(self.root)
        code, _, err = self.title("feat: x")
        self.assertEqual(code, 2)
        self.assertIn(str(caught.exception), err)

    def test_unreadable_message_file_exits_2_with_one_error_line(self):
        missing = str(Path(self.root) / "missing")
        for path in (missing, self.root):
            with self.subTest(path=path):
                code, out, err = self.run_cli("--message-file", path)
                self.assertEqual((code, out), (2, ""))
                self.assertEqual(len(err.splitlines()), 1)
                self.assertTrue(err.startswith(f"error: {path}: "), err)


    def test_every_type_is_accepted(self):
        for kind in check_commit_title.TYPES:
            with self.subTest(type=kind):
                self.assertEqual(self.title(f"{kind}: x")[0], 0)

    def test_old_ticket_type_names_are_rejected(self):
        for kind in ("feature", "bug", "tidy-up", "rules"):
            with self.subTest(type=kind):
                self.assert_fails(self.title(f"{kind}: x"), f"type '{kind}' is not allowed")

    def test_types_are_the_seven_in_order(self):
        self.assertEqual(
            check_commit_title.TYPES, ("feat", "fix", "docs", "refactor", "test", "perf", "chore")
        )

    def test_missing_commits_table_is_not_an_error(self):
        (Path(self.root) / ".claude" / "keel.toml").write_text(
            'version = 1\n[project]\nowners = ["acme"]\n'
        )
        self.assertEqual(self.title("feat: x")[0], 0)
        self.assert_fails(self.title("feat(core): x"), "no scopes are configured")

    def test_commits_types_key_is_rejected_as_unknown(self):
        (Path(self.root) / ".claude" / "keel.toml").write_text(
            'version = 1\n[project]\nowners = ["acme"]\n[commits]\ntypes = ["feat"]\n'
        )
        code, _, err = self.title("feat: x")
        self.assertEqual(code, 2)
        self.assertIn("commits.types", err)

    def test_tickets_table_is_rejected_as_unknown(self):
        (Path(self.root) / ".claude" / "keel.toml").write_text(
            'version = 1\n[project]\nowners = ["acme"]\n[tickets.types]\nfeature = "feat"\n'
        )
        code, _, err = self.title("feat: x")
        self.assertEqual(code, 2)
        self.assertIn("tickets", err)


class MessageTest(CliCase):
    SIGNOFF = "Signed-off-by: Ada Lovelace <ada@example.com>"

    def test_title_and_signoff_passes(self):
        self.assertEqual(self.message(f"fix: x\n\n{self.SIGNOFF}\n")[0], 0)

    def test_missing_trailer_rejected(self):
        self.assert_fails(self.message("fix: x\n"), "message error: missing Signed-off-by trailer")

    def test_body_line_rejected(self):
        self.assert_fails(
            self.message(f"fix: x\n\nsome body\n\n{self.SIGNOFF}\n"),
            "message error: a commit has no body",
        )

    def test_co_authored_by_rejected(self):
        self.assert_fails(
            self.message(f"fix: x\n\n{self.SIGNOFF}\nCo-Authored-By: Bob <bob@example.com>\n"),
            "message error: a commit has no body",
        )

    def test_malformed_trailer_rejected(self):
        for trailer in ("Signed-off-by: Ada Lovelace", "Signed-off-by: <ada@example.com>"):
            with self.subTest(trailer=trailer):
                self.assert_fails(
                    self.message(f"fix: x\n\n{trailer}\n"),
                    "message error: Signed-off-by must have the form 'Name <email>'",
                )

    def test_blank_line_must_follow_title(self):
        self.assert_fails(
            self.message(f"fix: x\n{self.SIGNOFF}\n"), "message error: a blank line must follow the title"
        )

    def test_duplicate_identity_rejected(self):
        self.assert_fails(
            self.message(f"fix: x\n\n{self.SIGNOFF}\n{self.SIGNOFF}\n"),
            "duplicate Signed-off-by: Ada Lovelace",
        )

    def test_duplicate_identity_never_prints_a_raw_control_character(self):
        signoff = "Signed-off-by: A\x1b[2J <a@b.c>"
        errors = check_commit_title.check_message(f"fix: x\n\n{signoff}\n{signoff}\n", [], False)
        self.assertIn("message error: duplicate Signed-off-by: A<U+001B>[2J", errors)
        self.assertNotIn("\x1b", "".join(errors))

    def test_two_identities_pass(self):
        other = "Signed-off-by: Bob <bob@example.com>"
        self.assertEqual(self.message(f"fix: x\n\n{self.SIGNOFF}\n{other}\n")[0], 0)

    def test_bad_title_in_message_rejected(self):
        self.assert_fails(self.message(f"wip: x\n\n{self.SIGNOFF}\n"), "title error: type 'wip'")

    def test_git_commit_s_output_passes(self):
        git = lambda *a: subprocess.run(
            ["git", "-c", "core.hooksPath=/dev/null", "-c", "commit.gpgsign=false", *a], cwd=self.root, check=True, capture_output=True, text=True
        ).stdout
        git("init", "-q")
        git("config", "user.name", "Ada Lovelace")
        git("config", "user.email", "ada@example.com")
        git("commit", "-q", "-s", "--allow-empty", "-m", "fix: x")
        self.assertEqual(self.message(git("log", "-1", "--format=%B"))[0], 0)


if __name__ == "__main__":
    unittest.main()
