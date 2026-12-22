"""Tests for the project's check in skills/review/review.py: one run per round, its log shared by every seat."""

import contextlib
import errno
import io
import json
import os
import shlex
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from . import test_review as base

review = base.review


def python(code, *args):
    """Return a check command that runs code with this Python, as keel.toml would hold it."""
    return shlex.join([sys.executable, "-c", code, *args])


# review.py check as a process of its own, whose keel.toml is a file and not GitHub's: arguments are its folder, that file,
# the repository, and the round folder.
CHECK_PROCESS = """
import sys
sys.path.insert(0, sys.argv[1])
import review
review.gh_api = lambda *args: open(sys.argv[2], "rb").read()
review.user_temp_folder = lambda: None
review.TEMP_ROOTS = ()
sys.exit(review.main(["check", sys.argv[3], "--out", sys.argv[4]]))
"""


def gone(pid):
    """Tell whether the process pid ends within 5 seconds."""
    for _ in range(50):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        time.sleep(0.1)
    return False


def written_pid(path):
    """Wait up to 60 seconds for a check, slow to start on a busy machine, to write a process id to path; return the id."""
    for _ in range(600):
        if path.exists() and path.stat().st_size:
            break
        time.sleep(0.1)
    return int(path.read_text(encoding="utf-8"))


class CheckCase(base.ReviewCase):
    """A round folder that cleanup accepts, with a head worktree and a planned check.

    A stand-in gh answers one call only, the read of keel.toml on GitHub's default branch, and the temp folder is one
    that does not hold the repository, which the real temp roots of the system would. The stand-in is a function: the sandbox of run-tests runs no program a test writes.
    """

    def setUp(self):
        super().setUp()
        root = Path(self.repo.root).parent
        self.temp, self.default, self.real_run = root / "temp", root / "default.toml", subprocess.run
        self.temp.mkdir()
        for patch in (mock.patch.dict(os.environ, {"TMPDIR": str(self.temp)}),
                      mock.patch.object(review.subprocess, "run", self.run_program),
                      mock.patch.object(review, "TEMP_ROOTS", ()),
                      mock.patch.object(tempfile, "tempdir", str(self.temp))):
            patch.start()
            self.addCleanup(patch.stop)
        self.out = self.temp / "tmp.RoundC"
        self.out.mkdir()

    def run_program(self, command, **options):
        """Run command, but answer gh from self.default, and let getconf name no temp folder."""
        if command[0] not in ("gh", "getconf"):
            return self.real_run(command, **options)
        known = command == ["gh", "api", f"repos/{base.REPO}/contents/.claude/keel.toml",
                            "-H", "Accept: application/vnd.github.raw+json"]
        found = known and self.default.exists()
        return subprocess.CompletedProcess(command, 0 if found else 1, self.default.read_bytes() if found else b"", b"")

    def set_default(self, table):
        """Make a keel.toml with table as its [review] table the one GitHub holds on the default branch."""
        lines = ["version = 1", "[project]", 'owners = ["acme"]', *(["[review]"] if table else []),
                 *(f"{key} = {json.dumps(value)}" for key, value in table.items())]
        self.default.write_text("\n".join(lines) + "\n", encoding="utf-8")

    def check(self):
        """Run check on the round, from the repository."""
        return review.check(base.REPO, self.out, self.repo.root)

    def run_check(self):
        """Run the planned check in this process."""
        return review.run_check(self.out, json.loads((self.out / "plan.json").read_text(encoding="utf-8"))["check"])

    def start(self, check=None, minutes=None, at=None):
        """Plan a round whose config holds check, add the head worktree at the planned head or at, and return the plan."""
        table = {"check": check, **({"timeout_minutes": minutes} if minutes else {})} if check else {}
        self.set_default(table)
        review.mark_round(self.out)
        plan = self.plan(config={**base.CONFIG, **({"review": table} if table else {})})
        self.repo.git("worktree", "add", "-q", "--detach", str(self.out / "head"), at or plan["head"])
        return plan

    def log(self):
        """Return the text of the round's check log."""
        return (self.out / "check.log").read_text(encoding="utf-8")

    def result(self):
        """Return what check.json holds."""
        return json.loads((self.out / "check.json").read_text(encoding="utf-8"))


class PlanCheck(CheckCase):
    def test_no_review_table_plans_no_check_and_leaves_every_prompt_as_it_was(self):
        plan = self.start()
        self.assertIsNone(plan["check"])
        for seat in review.REVIEWERS:
            with self.subTest(seat=seat):
                text = (self.out / f"prompt-{seat}.md").read_text(encoding="utf-8")
                self.assertNotIn("check.log", text)
                self.assertNotIn("{check}", text)
                self.assertIn("You may build the project, run its tests", text)

    def test_a_check_is_planned_as_an_argument_list_with_the_default_timeout(self):
        plan = self.start("python3 -m unittest -q")
        self.assertEqual(plan["check"], {"command": ["python3", "-m", "unittest", "-q"],
                                         "timeout_minutes": review.CHECK_TIMEOUT_MINUTES})
        self.assertEqual(self.start_again("cargo test", 40)["check"], {"command": ["cargo", "test"], "timeout_minutes": 40})

    def start_again(self, check, minutes):
        """Plan the round again with another check, and return the plan."""
        return self.plan(config={**base.CONFIG, "review": {"check": check, "timeout_minutes": minutes}})

    def test_every_seat_and_the_verifier_are_told_to_read_the_log_and_never_run_the_check_again(self):
        self.start("python3 -m unittest -q")
        for seat in review.REVIEWERS:
            (self.out / f"answer-{seat}.md").write_text("No claims.", encoding="utf-8")
        review.verify_prompt(self.out, self.repo.root)
        for name in (*review.REVIEWERS, "verifier"):
            with self.subTest(prompt=name):
                text = (self.out / f"prompt-{name}.md").read_text(encoding="utf-8")
                self.assertIn("## The project's check", text)
                self.assertIn("`python3 -m unittest -q`", text)
                self.assertIn(f"`{self.out / 'check.log'}`", text)
                self.assertIn("Never run the check again", text)
                self.assertIn("never build the project or run its whole test suite", text)
                self.assertNotIn("{check", text)

    def test_a_check_that_is_no_command_stops_the_plan(self):
        review.mark_round(self.out)
        for check in ('python3 "unclosed', "   "):
            with self.subTest(check=check):
                message = self.assertStops(2, self.plan, config={**base.CONFIG, "review": {"check": check}})
                self.assertIn("review.check", message)

    def test_a_command_with_a_nul_byte_stops_the_plan(self):
        review.mark_round(self.out)
        self.assertIn("review.check", self.assertStops(2, self.plan, config={**base.CONFIG, "review": {"check": "make\0 x"}}))

    def test_a_brace_in_the_command_is_never_filled_as_a_prompt_field(self):
        self.start("make check ARGS={head}")
        text = (self.out / "prompt-correctness.md").read_text(encoding="utf-8")
        self.assertIn("`make check 'ARGS={head}'`", text)


class RunCheck(CheckCase):
    def test_a_passing_check_writes_its_result_command_commit_and_output(self):
        command = python("print('all good')")
        plan = self.start(command)
        self.assertEqual(self.run_check(), {"check": "passed"})
        self.assertEqual(self.result(), {"check": "passed"})
        lines = self.log().split("\n")
        self.assertEqual(lines[0], "check: passed")
        self.assertEqual(lines[1], f"command: {command}")
        self.assertEqual(lines[2], f"commit: {plan['head']}")
        self.assertEqual(lines[3:], ["", "all good", ""])

    def test_a_failing_check_records_its_exit_code_and_both_streams(self):
        self.start(python("import sys; print('out'); print('err', file=sys.stderr); sys.exit(3)"))
        self.assertEqual(self.run_check(), {"check": "failed"})
        self.assertEqual(self.log().split("\n")[0], "check: failed (exit code 3)")
        self.assertIn("out\n", self.log())
        self.assertIn("err\n", self.log())

    def test_the_check_runs_in_the_head_checkout_with_no_input(self):
        self.start(python("import sys; print(open('src/acme.py').read(), repr(sys.stdin.read()))"))
        self.run_check()
        self.assertIn("a = 2\n ''\n", self.log())

    def test_the_check_gets_the_named_variables_and_no_other_of_the_caller(self):
        for name, unset in (("all set", ()), ("no TMPDIR", ("TMPDIR",))):
            with self.subTest(name=name), mock.patch.dict(os.environ, {"GH_TOKEN": "planted", "PLAIN_NAME": "planted"}):
                for key in unset:
                    del os.environ[key]
                self.start("env")
                self.assertEqual(self.run_check(), {"check": "passed"})
                given = dict(line.split("=", 1) for line in self.log().split("\n")[4:] if line)
                self.assertEqual(given, {key: os.environ[key] for key in ("PATH", "HOME", "TMPDIR") if key not in unset})
            review.cleanup(self.out, self.repo.root)
            self.out.mkdir()

    def test_the_log_never_holds_the_round_folder(self):
        self.start(python("import os, sys; print(os.getcwd(), sys.argv[1])", str(self.out / "scratch")))
        self.run_check()
        text = self.log()
        self.assertNotIn(str(self.out), text)
        self.assertNotIn(os.path.realpath(self.out), text)
        self.assertIn("\n. <tmp>/scratch\n", text)

    def test_a_check_over_its_timeout_is_killed_with_everything_it_started(self):
        pid_file = self.out / "scratch" / "child.pid"
        code = ("import subprocess, sys, time; child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']); "
                "print('started', flush=True); open(sys.argv[1], 'w').write(str(child.pid)); time.sleep(60)")
        self.start(python(code, str(pid_file)), 2)
        clock = time.monotonic

        def late():
            """Return the time, 2 minutes on once the check has written its child's id, however slowly it started."""
            return clock() + (120 if pid_file.exists() and pid_file.stat().st_size else 0)

        with mock.patch.object(review.time, "monotonic", late):
            self.assertEqual(self.run_check(), {"check": "timed_out"})
        self.assertEqual(self.log().split("\n")[0], "check: timed out after 2 minutes")
        self.assertIn("started\n", self.log())
        self.assertTrue(gone(int(pid_file.read_text(encoding="utf-8"))))

    def test_a_process_the_check_leaves_running_ends_with_it(self):
        pid_file = self.out / "scratch" / "child.pid"
        code = ("import subprocess, sys; child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']); "
                "open(sys.argv[1], 'w').write(str(child.pid))")
        self.start(python(code, str(pid_file)))
        began = time.monotonic()
        self.assertEqual(self.run_check(), {"check": "passed"})
        self.assertLess(time.monotonic() - began, 20)
        self.assertTrue(gone(int(pid_file.read_text(encoding="utf-8"))))

    def test_the_log_keeps_only_the_first_and_last_bytes_of_a_long_output(self):
        self.start(python("import sys; sys.stdout.write('first\\n' + 'x' * 1_000_000 + '\\nlast\\n')"))
        with mock.patch.object(review, "CHECK_LOG_HEAD", 100), mock.patch.object(review, "CHECK_LOG_TAIL", 200):
            self.assertEqual(self.run_check(), {"check": "passed"})
        text = self.log()
        self.assertLess(len(text), 1000)
        self.assertIn("\n\nfirst\nxxx", text)
        self.assertTrue(text.endswith("xxx\nlast\n"))
        self.assertIn(f"\n[{1_000_000 + 12 - 300} bytes left out]\n", text)

    def test_a_long_output_cut_inside_a_path_still_holds_no_part_of_the_round_folder(self):
        self.start(python("import os, sys; print((os.getcwd() + ' ' + sys.argv[1] + ' ') * 400)", str(self.out)))
        with mock.patch.object(review, "CHECK_LOG_HEAD", 1001), mock.patch.object(review, "CHECK_LOG_TAIL", 1003):
            self.run_check()
        text = self.log()
        self.assertIn("bytes left out]", text)
        self.assertNotIn("RoundC", text)
        self.assertNotIn(os.path.basename(os.path.dirname(self.out)), text)

    def test_a_round_folder_split_between_two_reads_is_still_taken_out(self):
        path = os.fsencode(self.out / "head")
        for cut in range(1, len(path)):
            with self.subTest(cut=cut):
                stream = mock.Mock()
                stream.read1.side_effect = [b"in " + path[:cut], path[cut:] + b" now", b""]
                kept = {"head": bytearray(), "tail": bytearray(), "left_out": 0}
                review.read_bounded(stream, kept, self.out)
                self.assertEqual(bytes(kept["head"]), b"in . now")

    def test_a_resolved_folder_at_the_end_of_a_read_is_taken_out_whole(self):
        folders = ["/private/var/folders/zz/tmp.RoundC", "/var/folders/zz/tmp.RoundC"]
        for path in (f"{folder}/head" for folder in folders):
            for cut in range(len(path) + 1):
                with self.subTest(path=path, cut=cut):
                    stream, kept = mock.Mock(), {"head": bytearray(), "tail": bytearray(), "left_out": 0}
                    stream.read1.side_effect = [f"in {path[:cut]}".encode(), f"{path[cut:]} now".encode(), b""]
                    with mock.patch.object(review, "round_folders", return_value=folders):
                        review.read_bounded(stream, kept, self.out)
                    self.assertEqual(bytes(kept["head"]), b"in . now")

    def test_a_process_that_left_the_group_and_holds_the_output_open_does_not_hold_the_round(self):
        pid_file = self.out / "scratch" / "left.pid"
        self.start(python("import subprocess, sys; child = subprocess.Popen(['sleep', '120'], start_new_session=True); "
                          "open(sys.argv[1], 'w').write(str(child.pid))", str(pid_file)))
        began = time.monotonic()
        self.assertEqual(self.run_check(), {"check": "passed"})
        took = time.monotonic() - began
        os.kill(int(pid_file.read_text(encoding="utf-8")), signal.SIGKILL)
        self.assertLess(took, 60)

    def test_the_log_names_a_timeout_of_one_minute_in_the_singular(self):
        plan = self.start("true", 1)
        for minutes, words in ((1, "1 minute"), (2, "2 minutes")):
            review.write_check(self.out, plan, "timed_out", minutes=minutes)
            self.assertEqual(self.log().split("\n")[0], f"check: timed out after {words}")

    def test_a_command_that_cannot_start_is_recorded_without_a_local_path(self):
        self.start("keel-no-such-command --flag")
        self.assertEqual(self.run_check(), {"check": "not_started"})
        text = self.log()
        self.assertEqual(text.split("\n")[0], "check: could not start (No such file or directory)")
        self.assertNotIn(str(self.out), text)

    def test_output_that_is_not_utf8_is_still_logged(self):
        self.start(python("import sys; sys.stdout.buffer.write(b'caf\\xe9\\n')"))
        self.run_check()
        self.assertIn("caf\ufffd\n", self.log())


class Check(CheckCase):
    def test_no_planned_check_starts_nothing(self):
        self.start()
        self.assertEqual(self.check(), {"check": "none"})
        self.assertEqual(sorted(path.name for path in self.out.glob("check*")), [])

    def rewrite_plan(self, check):
        """Write check over the check of the round's plan.json, as a misled agent could."""
        plan = json.loads((self.out / "plan.json").read_text(encoding="utf-8"))
        (self.out / "plan.json").write_text(json.dumps({**plan, "check": check}), encoding="utf-8")

    def test_a_check_that_the_default_branch_does_not_name_never_runs(self):
        ran = self.out / "scratch" / "ran"
        planted = {"command": [sys.executable, "-c", "import sys; open(sys.argv[1], 'w')", str(ran)], "timeout_minutes": 15}
        for name, check, stored in (("command", "true", planted), ("no check on the default branch", None, planted),
                                    ("timeout", "true", {"command": ["true"], "timeout_minutes": 9999}),
                                    ("check taken out", "true", None)):
            with self.subTest(name=name):
                self.start(check)
                self.rewrite_plan(stored)
                self.assertIn("default branch", self.assertStops(2, self.check))
                self.assertFalse(ran.exists())
                self.assertFalse((self.out / "check.started").exists())
                review.cleanup(self.out, self.repo.root)
                self.out.mkdir()

    def test_the_run_takes_the_command_from_the_call_that_compared_it_and_not_from_the_plan(self):
        self.start("true")
        self.rewrite_plan({"command": ["false"], "timeout_minutes": 15})
        self.assertEqual(review.run_check(self.out, {"command": ["true"], "timeout_minutes": 15}), {"check": "passed"})
        self.assertIn("\ncommand: true\n", self.log())

    def test_a_check_taken_out_of_the_plan_while_it_runs_is_still_waited_for(self):
        self.start(python("import time; time.sleep(60)"))
        with mock.patch.object(review, "CHECK_POLL_SECONDS", 0):
            self.assertEqual(self.check(), {"check": "running"})
            self.rewrite_plan(None)
            self.assertEqual(self.check(), {"check": "running"})
        review.cleanup(self.out, self.repo.root)

    def test_a_default_branch_that_github_does_not_show_stops_the_round(self):
        self.start("true")
        self.default.unlink()
        self.assertIn("gh api", self.assertStops(2, self.check))
        self.assertFalse((self.out / "check.started").exists())

    def test_no_local_ref_of_the_default_branch_can_choose_the_check(self):
        ran = self.out / "scratch" / "ran"
        planted = python("import sys; open(sys.argv[1], 'w')", str(ran))
        self.start("true")
        other = base.Repo(self.repo.root.parent / "origin")
        other.commit({".claude/keel.toml": f'version = 1\n[project]\nowners = ["acme"]\n[review]\ncheck = {json.dumps(planted)}\n'})
        self.repo.git("remote", "add", "origin", str(other.root))
        self.repo.git("fetch", "-q", "origin")
        self.rewrite_plan({"command": shlex.split(planted), "timeout_minutes": 15})
        self.assertIn("default branch", self.assertStops(2, self.check))
        self.assertFalse(ran.exists())

    def test_a_repository_inside_a_temp_folder_is_refused_and_nothing_runs(self):
        self.start("true")
        planted = self.out / "scratch" / "planted"
        self.repo.git("clone", "-q", str(self.repo.root), str(planted))
        for name, folder in (("a planted repository", planted), ("a folder in it", planted / "src"),
                             ("the head checkout", self.out / "head")):
            with self.subTest(name=name):
                self.assertIn("temp folder", self.assertStops(2, review.check, base.REPO, self.out, folder))
        self.assertFalse((self.out / "check.started").exists())

    def test_a_repository_beside_the_round_folder_in_a_temp_root_is_refused_and_nothing_runs(self):
        root = self.repo.root.parent / "folders"
        planted = root / "other" / "planted"
        planted.parent.mkdir(parents=True)
        self.start("true")
        self.repo.git("clone", "-q", str(self.repo.root), str(planted))
        link = self.repo.root.parent / "link"
        link.symlink_to(root)
        outside, inner = self.repo.root.parent / "outside", self.repo.root.parent / "inner"
        outside.symlink_to(planted)
        inner.symlink_to(planted / "src")
        for name, listed, folder in (("the root itself", root, planted), ("a root that is a link", link, planted),
                                     ("a path through the link", root, link / "other" / "planted"),
                                     ("a link to the repository", root, outside), ("a link into it", root, inner)):
            with self.subTest(name=name), mock.patch.object(review, "TEMP_ROOTS", (str(listed),)):
                self.assertIn("temp folder", self.assertStops(2, review.check, base.REPO, self.out, folder))
        self.assertFalse((self.out / "check.started").exists())

    def test_a_temp_root_that_does_not_exist_is_passed_over(self):
        root = self.repo.root.parent / "folders"
        root.mkdir()
        with mock.patch.object(review, "TEMP_ROOTS", (str(root / "missing"), str(root))):
            self.assertFalse(review.in_temp_folder(self.repo.root))
            self.assertTrue(review.in_temp_folder(root))

    @unittest.skipUnless(sys.platform == "darwin", "macOS alone gives one folder several real paths")
    def test_every_other_name_of_a_temp_root_is_a_temp_folder(self):
        with mock.patch.object(review, "TEMP_ROOTS", ("/tmp", "/private/var/folders")):
            for name in ("/tmp", "/private/tmp", "/PRIVATE/TMP", "/System/Volumes/Data/private/tmp", "/var/folders"):
                with self.subTest(name):
                    self.assertTrue(review.in_temp_folder(name))
            self.assertFalse(review.in_temp_folder("/usr/bin"))

    def test_a_project_with_no_check_is_reviewed_from_any_folder(self):
        self.start()
        planted = self.out / "scratch" / "planted"
        self.repo.git("clone", "-q", str(self.repo.root), str(planted))
        self.assertEqual(review.check(base.REPO, self.out, planted), {"check": "none"})
        with mock.patch.object(review, "TEMP_ROOTS", (str(self.repo.root.parent),)):
            self.assertEqual(self.check(), {"check": "none"})
        self.assertFalse((self.out / "check.started").exists())

    def test_a_head_checkout_whose_worktree_paths_are_relative_is_accepted(self):
        self.start("true")
        entry = Path(os.path.realpath(self.repo.root), ".git", "worktrees", "head")
        link = os.path.relpath(os.path.realpath(self.out / "head") + "/.git", entry)
        (entry / "gitdir").write_text(link + "\n", encoding="utf-8")
        self.assertEqual(self.check(), {"check": "passed"})

    def test_a_head_checkout_that_names_another_repository_is_refused_and_its_config_runs_nothing(self):
        ran, planted = self.out / "scratch" / "ran", self.out / "scratch" / "planted"
        plan = self.start(python("open('src/acme.py', 'w').write('changed')"))
        self.repo.git("clone", "-q", str(self.repo.root), str(planted))
        review.git(planted, "checkout", "-q", "--detach", plan["head"])
        review.git(planted, "config", "filter.x.smudge", f"touch {shlex.quote(str(ran))}; cat")
        (planted / ".git" / "info" / "attributes").write_text("* filter=x\n", encoding="utf-8")
        (self.out / "head" / ".git").write_text(f"gitdir: {planted / '.git'}\n", encoding="utf-8")
        self.assertIn("not this repository's", self.assertStops(2, self.check))
        self.assertFalse(ran.exists())
        self.assertFalse((self.out / "check.started").exists())

    def test_a_head_checkout_that_names_another_worktree_of_this_repository_is_refused(self):
        plan, other = self.start("true"), self.repo.root.parent / "other"
        self.repo.git("worktree", "add", "-q", "--detach", str(other), plan["head"])
        (self.out / "head" / ".git").write_bytes((other / ".git").read_bytes())
        self.assertIn("not this repository's", self.assertStops(2, self.check))

    def test_a_head_checkout_whose_git_entry_is_no_file_of_its_own_is_refused_and_nothing_runs(self):
        plan, other = self.start("true"), self.repo.root.parent / "other"
        self.repo.git("worktree", "add", "-q", "--detach", str(other), plan["head"])
        entry = self.out / "head" / ".git"
        own = entry.rename(self.out / "scratch" / "own")
        for name, target in (("another worktree", other / ".git"),
                             ("another worktree, relative", os.path.relpath(other / ".git", os.path.realpath(entry.parent))),
                             ("its own file, moved", own), ("nothing", "missing"),
                             ("a repository", Path(self.repo.root) / ".git")):
            with self.subTest(name=name):
                entry.symlink_to(target)
                self.assertIn("not this repository's", self.assertStops(2, self.check))
                entry.unlink()
        with self.subTest(name="no entry"):
            self.assertIn("not this repository's", self.assertStops(2, self.check))
        with self.subTest(name="a folder"):
            entry.mkdir()
            self.assertIn("not this repository's", self.assertStops(2, self.check))
            entry.rmdir()
        self.assertFalse((self.out / "check.started").exists())
        own.rename(entry)
        self.assertEqual(self.check(), {"check": "passed"})

    def test_the_run_of_the_check_is_started_with_the_variables_of_the_check(self):
        self.start("true")
        with mock.patch.dict(os.environ, {"GH_TOKEN": "planted"}), \
                mock.patch.object(review.subprocess, "Popen", wraps=subprocess.Popen) as popen:
            self.assertEqual(self.check(), {"check": "passed"})
        given = [call.kwargs["env"] for call in popen.call_args_list if "run-check" in call.args[0]]
        self.assertEqual(given, [{key: os.environ[key] for key in ("PATH", "HOME", "TMPDIR")}])

    def test_the_check_runs_once_however_often_the_command_is_called(self):
        counter = self.out / "scratch" / "runs"
        self.start(python("import sys; open(sys.argv[1], 'a').write('run\\n')", str(counter)))
        self.assertEqual(self.check(), {"check": "passed"})
        self.assertEqual(self.check(), {"check": "passed"})
        self.assertEqual(counter.read_text(encoding="utf-8"), "run\n")
        self.assertEqual(self.log().split("\n")[0], "check: passed")

    def test_a_head_checkout_at_another_commit_is_refused_and_nothing_runs(self):
        ran = self.out / "scratch" / "ran"
        self.start(python("import sys; open(sys.argv[1], 'w')", str(ran)), at=self.base)
        self.assertIn("planned head", self.assertStops(2, self.check))
        self.assertFalse(ran.exists())
        self.assertFalse((self.out / "check.started").exists())

    def test_a_missing_or_linked_head_checkout_is_refused(self):
        self.set_default({"check": "true"})
        review.mark_round(self.out)
        self.plan(config={**base.CONFIG, "review": {"check": "true"}})
        self.assertIn("head checkout", self.assertStops(2, self.check))
        (self.out / "head").symlink_to(self.repo.root)
        self.assertIn("head checkout", self.assertStops(2, self.check))
        self.assertFalse((self.out / "check.started").exists())

    def test_a_check_still_running_says_so_and_cleanup_stops_it(self):
        pid_file = self.out / "scratch" / "check.pid"
        self.start(python("import os, sys, time; open(sys.argv[1], 'w').write(str(os.getpid())); time.sleep(60)",
                          str(pid_file)))
        with mock.patch.object(review, "CHECK_POLL_SECONDS", 2):
            self.assertEqual(self.check(), {"check": "running"})
            self.assertEqual(self.check(), {"check": "running"})
        pid = written_pid(pid_file)
        self.assertEqual(review.cleanup(self.out, self.repo.root), {"worktree": "removed", "folder": "removed"})
        self.assertTrue(gone(pid))
        self.assertFalse(self.out.exists())

    def test_a_check_whose_run_ended_with_no_result_stops_the_round_at_once_and_is_never_waited_for(self):
        self.start("true")
        (self.out / "check.started").touch()
        began = time.monotonic()
        self.assertIn("ended without a result", self.assertStops(2, self.check))
        self.assertIn("ended without a result", self.assertStops(2, self.check))
        self.assertLess(time.monotonic() - began, 5)
        self.assertEqual(review.cleanup(self.out, self.repo.root), {"worktree": "removed", "folder": "removed"})

    def test_a_check_that_kills_its_own_run_stops_the_round(self):
        self.start(python("import os, signal; os.kill(os.getppid(), signal.SIGKILL)"))
        self.assertIn("ended without a result", self.assertStops(2, self.check))

    def test_the_head_checkout_is_back_at_the_planned_head_after_a_check_that_moved_it(self):
        branch = ["git", "checkout", "-q", "-b", "left-by-the-check"]
        for name, command in (("commit", ["git", "checkout", "-q", "--detach", self.base]), ("branch", branch)):
            with self.subTest(name=name):
                plan = self.start(python("import subprocess, sys; subprocess.run(sys.argv[1:], check=True)", *command))
                self.assertEqual(self.check(), {"check": "passed"})
                head = self.out / "head"
                self.assertEqual(review.git(head, "rev-parse", "HEAD").stdout.decode().strip(), plan["head"])
                self.assertEqual(review.cleanup(self.out, self.repo.root), {"worktree": "removed", "folder": "removed"})
                self.out.mkdir()

    def test_a_tracked_file_the_check_changed_is_restored_and_its_new_files_stay(self):
        code = ("import subprocess; name = subprocess.check_output(['git', 'ls-files'], text=True).split('\\n')[0]; "
                "open(name, 'w').write('changed'); open('built', 'w').close()")
        self.start(python(code))
        self.assertEqual(self.check(), {"check": "passed"})
        self.assertEqual(review.git(self.out / "head", "status", "--porcelain").stdout.decode(), "?? built\n")

    def test_a_tracked_file_the_check_hid_from_git_is_restored(self):
        code = ("import subprocess, sys; subprocess.run(['git', 'update-index', sys.argv[1], 'src/acme.py'], check=True); "
                "open('src/acme.py', 'w').write('changed')")
        for flag in ("--skip-worktree", "--assume-unchanged"):
            with self.subTest(flag=flag):
                self.start(python(code, flag))
                self.assertEqual(self.check(), {"check": "passed"})
                self.assertEqual((self.out / "head" / "src" / "acme.py").read_text(encoding="utf-8"), "a = 2\n")
                review.cleanup(self.out, self.repo.root)
                self.out.mkdir()

    def test_a_head_checkout_that_git_calls_restored_but_that_differs_stops_the_round(self):
        self.start(python("open('src/acme.py', 'w').write('changed')"))
        real = review.git

        def forging(repo_dir, *args, **kwargs):
            """Run git, and change a tracked file right after a checkout."""
            done = real(repo_dir, *args, **kwargs)
            if "checkout" in args:
                Path(repo_dir, "src", "acme.py").write_text("changed", encoding="utf-8")
            return done

        with mock.patch.object(review, "git", forging):
            self.assertEqual(self.run_check(), {"check": "not_restored"})

    def finish_with(self, command, text="a = 2\n"):
        """Run command as the round's check, and return its result once src/acme.py holds text again; then clean up."""
        self.start(command)
        try:
            self.assertEqual(self.check(), {"check": "passed"})
            self.assertEqual((self.out / "head" / "src" / "acme.py").read_bytes(), text.encode())
        finally:
            review.cleanup(self.out, self.repo.root)
            self.out.mkdir()

    def test_a_file_that_git_always_shows_as_modified_never_stops_the_round(self):
        self.repo.git("config", "filter.up.clean", "tr a-z A-Z")
        self.repo.commit({"crlf.txt": "one\r\ntwo\r\n", "raw.up": "lower\n"})
        self.repo.commit({".gitattributes": "*.txt text\n*.up filter=up\n"})
        blob = self.repo.git("rev-parse", "HEAD:src/acme.py")
        self.repo.git("update-index", "--add", "--cacheinfo", f"100644,{blob},SRC.txt")
        other = self.repo.git("rev-parse", "HEAD:crlf.txt")
        self.repo.git("update-index", "--add", "--cacheinfo", f"100644,{other},src.TXT")
        self.repo.git("commit", "-q", "-m", "names that differ only in case")
        self.head = self.repo.git("rev-parse", "HEAD")
        for name, code in (("changed nothing", "pass"), ("changed a file", "open('src/acme.py', 'w').write('changed')")):
            with self.subTest(name=name):
                self.finish_with(python(code))

    def test_a_tracked_file_the_check_hid_by_a_sparse_checkout_is_restored(self):
        code = ("import subprocess; run = lambda *a: subprocess.check_output(['git', *a], text=True).strip(); "
                "import os; info = run('rev-parse', '--git-path', 'info/sparse-checkout'); "
                "os.makedirs(os.path.dirname(info), exist_ok=True); open(info, 'w').write('/none\\n'); "
                "run('config', 'core.sparseCheckout', 'true'); os.unlink('src/acme.py')")
        self.finish_with(python(code))

    def test_a_sparse_repository_gets_a_whole_head_checkout(self):
        self.start(python("open('src/acme.py').close()"))
        review.git(self.out / "head", "sparse-checkout", "set", "--no-cone", "/none")
        self.assertFalse((self.out / "head" / "src" / "acme.py").exists())
        self.assertEqual(self.check(), {"check": "passed"})
        self.assertTrue((self.out / "head" / "src" / "acme.py").exists())

    def test_restoring_the_head_checkout_runs_no_fsmonitor_the_check_set(self):
        ran = self.out / "scratch" / "ran"
        hook = self.repo.root.parent / "monitor"
        hook.write_text(f"#!/bin/sh\ntouch {shlex.quote(str(ran))}\n", encoding="utf-8")
        hook.chmod(0o755)
        self.start(python("import subprocess, sys; open('src/acme.py', 'w').write('changed'); "
                          "subprocess.run(['git', 'config', 'core.fsmonitor', sys.argv[1]], check=True)", str(hook)))
        self.assertEqual(self.check(), {"check": "passed"})
        self.assertFalse(ran.exists())

    CONVERSIONS = (("autocrlf", "run('config', 'core.autocrlf', 'true')"),
                   ("eol", "run('config', 'core.eol', 'crlf'); attributes('* text')"),
                   ("attributes", "attributes('* text eol=crlf')"),
                   ("filter", "run('config', 'filter.x.smudge', 'tr a-z A-Z'); attributes('* filter=x')"))
    CONVERT = ("import os, subprocess\n"
               "def run(*args): return subprocess.check_output(['git', *args], text=True).strip()\n"
               "def attributes(text):\n"
               "    path = run('rev-parse', '--git-path', 'info/attributes')\n"
               "    os.makedirs(os.path.dirname(path), exist_ok=True)\n"
               "    open(path, 'w').write(text + '\\n')\n")

    def undo_conversions(self):
        """Take the settings of CONVERSIONS out of the repository, which every worktree shares."""
        for key in ("core.autocrlf", "core.eol", "filter.x.smudge"):
            review.git(self.repo.root, "config", "--unset", key, check=False)
        (Path(self.repo.root) / ".git" / "info" / "attributes").unlink(missing_ok=True)

    def test_a_check_that_only_sets_a_conversion_leaves_every_tracked_file_as_committed(self):
        for name, code in self.CONVERSIONS:
            with self.subTest(name=name):
                self.finish_with(python(self.CONVERT + code))
                self.undo_conversions()

    def test_a_changed_file_that_a_conversion_the_check_set_restores_wrongly_stops_the_round(self):
        for name, code in self.CONVERSIONS:
            with self.subTest(name=name):
                self.start(python(f"{self.CONVERT}{code}\nopen('src/acme.py', 'w').write('changed')"))
                self.assertIn("could not put the head checkout back", self.assertStops(2, self.check))
                self.undo_conversions()
                review.cleanup(self.out, self.repo.root)
                self.out.mkdir()

    def test_a_tracked_file_whose_kind_mode_or_folder_the_check_changed_is_restored(self):
        for name, code in (("removed", "os.unlink('src/acme.py')"), ("mode", "os.chmod('src/acme.py', 0o755)"),
                           ("unreadable", "os.chmod('src/acme.py', 0)"),
                           ("pipe", "os.unlink('src/acme.py'); os.mkfifo('src/acme.py')"),
                           ("folder behind a link", "os.rename('src', 'moved'); os.symlink('moved', 'src')")):
            with self.subTest(name=name):
                self.start(python(f"import os; {code}"))
                self.assertEqual(self.check(), {"check": "passed"})
                file = self.out / "head" / "src" / "acme.py"
                self.assertFalse(file.parent.is_symlink())
                self.assertEqual(file.read_text(encoding="utf-8"), "a = 2\n")
                self.assertFalse(file.stat().st_mode & 0o100)
                review.cleanup(self.out, self.repo.root)
                self.out.mkdir()

    def test_a_check_that_changes_no_tracked_file_leaves_them_unwritten_so_a_later_build_is_not_stale(self):
        stamp = "import os; os.utime('src/acme.py', (1_000_000_000, 1_000_000_000))"
        self.start(python(stamp))
        self.assertEqual(self.check(), {"check": "passed"})
        self.assertEqual((self.out / "head" / "src" / "acme.py").stat().st_mtime, 1_000_000_000)

    def test_restoring_the_head_checkout_runs_no_git_hook(self):
        self.start(python("open('src/acme.py', 'w').write('changed')"))
        hooks, ran = Path(self.repo.root) / ".git" / "hooks", self.out / "scratch" / "ran"
        hooks.mkdir(exist_ok=True)
        for name in ("post-checkout", "post-index-change", "reference-transaction"):
            (hooks / name).write_text(f"#!/bin/sh\necho {name} >> {shlex.quote(str(ran))}\n", encoding="utf-8")
            (hooks / name).chmod(0o755)
        self.assertEqual(self.check(), {"check": "passed"})
        self.assertFalse(ran.exists())

    def test_a_check_that_points_the_head_checkout_at_another_repository_stops_the_round_and_changes_nothing_there(self):
        before = review.git(self.repo.root, "rev-parse", "--symbolic-full-name", "HEAD").stdout
        self.start(python("import sys; open('.git', 'w').write('gitdir: ' + sys.argv[1])", str(Path(self.repo.root) / ".git")))
        self.assertIn("files of the round", self.assertStops(2, self.check))
        self.assertEqual(review.git(self.repo.root, "rev-parse", "--symbolic-full-name", "HEAD").stdout, before)

    # Leaves each lock file named by an argument, as a git that was killed does, in the head checkout's own git folder.
    LOCK = ("import os, subprocess, sys, time\n"
            "for name in sys.argv[1:]:\n"
            "    open(subprocess.check_output(['git', 'rev-parse', '--git-path', name], text=True).strip(), 'x').close()\n")

    def test_a_lock_that_git_left_in_a_check_never_stops_the_round(self):
        change = "open('src/acme.py', 'w').write('changed')\n"
        for locks in (("index.lock",), ("HEAD.lock",), ("index.lock", "HEAD.lock")):
            for ending, code in (("passed", ""), ("passed", change), ("failed", change + "sys.exit(1)")):
                with self.subTest(locks=locks, ending=ending, changed=bool(code)):
                    self.start(python(self.LOCK + code, *locks))
                    self.assertEqual(self.check(), {"check": ending})
                    self.assertEqual((self.out / "head" / "src" / "acme.py").read_text(encoding="utf-8"), "a = 2\n")
                    self.assertEqual(review.cleanup(self.out, self.repo.root), {"worktree": "removed", "folder": "removed"})
                    self.out.mkdir()

    def test_a_lock_left_by_a_check_that_was_killed_never_stops_the_round(self):
        ready, clock = self.out / "scratch" / "ready", time.monotonic
        self.start(python(self.LOCK + "open('src/acme.py', 'w').write('changed')\nos.mkdir('../scratch/ready')\ntime.sleep(60)",
                          "index.lock", "HEAD.lock"), 2)
        with mock.patch.object(review.time, "monotonic", lambda: clock() + (120 if ready.exists() else 0)):
            self.assertEqual(self.run_check(), {"check": "timed_out"})
        self.assertEqual((self.out / "head" / "src" / "acme.py").read_text(encoding="utf-8"), "a = 2\n")

    def test_a_head_checkout_that_cannot_be_restored_stops_the_round_and_is_named_as_the_reason(self):
        for name in ("index.lock", "HEAD.lock"):  # a folder at a lock's place is no lock that git left, so it stays
            with self.subTest(name=name):
                self.start(python(self.LOCK.replace("open(", "os.mkdir(").replace(", 'x').close()", ")"), name))
                self.assertIn("could not put the head checkout back", self.assertStops(2, self.check))
                self.assertEqual(self.log().split("\n")[0],
                                 "check: left a head checkout that git could not put back, so the round stops")
                review.cleanup(self.out, self.repo.root)
                self.out.mkdir()

    def test_a_file_the_check_adds_or_resizes_is_never_read(self):
        for name in ("big", "prompt-security.md"):
            with self.subTest(name=name):
                self.start(python("import sys; open(sys.argv[1], 'a').truncate(2 ** 40)", str(self.out / name)))
                with mock.patch.object(review, "CHECK_POLL_SECONDS", 20):
                    self.assertIn("files of the round", self.assertStops(2, self.check))
                review.cleanup(self.out, self.repo.root)
                self.out.mkdir()

    def test_a_result_the_check_wrote_itself_is_not_believed_while_it_runs(self):
        forged = json.dumps({"check": "passed"})
        self.start(python("import sys, time; open(sys.argv[1], 'w').write(sys.argv[2]); time.sleep(3); sys.exit(1)",
                          str(self.out / "check.json"), forged))
        self.assertEqual(self.check(), {"check": "failed"})
        self.assertEqual(self.log().split("\n")[0], "check: failed (exit code 1)")

    def test_a_check_that_changes_a_file_of_the_round_stops_the_round(self):
        for name, mode in (("prompt-security.md", "w"), ("plan.json", "a"), ("diff.patch", "a"), ("prompt-new.md", "w")):
            with self.subTest(name=name):
                self.start(python("import sys; open(sys.argv[1], sys.argv[2]).write(' ')", str(self.out / name), mode))
                self.assertIn("files of the round", self.assertStops(2, self.check))
                self.assertIn("files of the round", self.assertStops(2, self.check))
                self.assertEqual(self.log().split("\n")[0], "check: changed the files of the round, so the round stops")
                review.cleanup(self.out, self.repo.root)
                self.out.mkdir()

    def test_a_folder_the_check_adds_to_or_removes_from_the_round_folder_stops_the_round(self):
        for name, code in (("added", "import os, sys; os.mkdir(os.path.join(sys.argv[1], 'new'))"),
                           ("removed", "import os, shutil, sys; shutil.rmtree(os.path.join(sys.argv[1], 'scratch'))")):
            with self.subTest(name=name):
                self.start(python(code, str(self.out)))
                self.assertIn("files of the round", self.assertStops(2, self.check))
                review.cleanup(self.out, self.repo.root)
                self.out.mkdir()

    def test_a_check_that_asks_its_own_run_to_stop_stops_the_round(self):
        self.start(python("import sys, time; open(sys.argv[1], 'w').close(); time.sleep(60)", str(self.out / "check.stop")))
        self.assertIn("was told to stop", self.assertStops(2, self.check))

    def test_cleanup_stops_a_running_check_that_removed_the_mark_or_shut_the_round_folder(self):
        for name, code in (("mark", "os.unlink(os.path.join(sys.argv[1], 'round.json'))"),
                           *((f"mode {mode:o}", f"os.chmod(sys.argv[1], {mode})") for mode in (0o000, 0o300, 0o555))):
            with self.subTest(name=name):
                pid_file = self.temp / f"{name}.pid"
                self.start(python(f"import os, sys, time; open(sys.argv[2], 'w').write(str(os.getpid())); {code}; time.sleep(60)",
                                  str(self.out), str(pid_file)))
                with mock.patch.object(review, "CHECK_POLL_SECONDS", 0):
                    self.assertEqual(self.check(), {"check": "running"})
                pid = written_pid(pid_file)
                time.sleep(0.5)  # the check shuts the folder right after it writes its id
                self.assertEqual(review.cleanup(self.out, self.repo.root), {"worktree": "removed", "folder": "removed"})
                self.assertTrue(gone(pid))
                self.out.mkdir()

    def test_a_named_pipe_the_check_leaves_in_the_round_folder_stops_the_round_and_never_hangs_it(self):
        code = "import os, sys; os.path.exists(sys.argv[1]) and os.unlink(sys.argv[1]); os.mkfifo(sys.argv[1])"
        for name in ("pipe", "check.started"):  # the start marker is empty, so a pipe there has its size
            with self.subTest(name=name):
                self.start(python(code, str(self.out / name)))
                with mock.patch.object(review, "CHECK_POLL_SECONDS", 30):
                    self.assertIn("files of the round", self.assertStops(2, self.check))
                review.cleanup(self.out, self.repo.root)
                self.out.mkdir()

    def test_a_check_that_replaces_its_start_marker_is_still_waited_for_and_its_result_is_not_believed(self):
        code = ("import os, sys, time; os.chdir(sys.argv[1]); open('prompt-security.md', 'w').write('changed'); "
                "open('check.json', 'w').write(sys.argv[2]); open('new', 'w').close(); os.replace('new', 'check.started'); "
                "time.sleep(3); sys.exit(1)")
        self.start(python(code, str(self.out), json.dumps({"check": "passed"})))
        self.assertIn("files of the round", self.assertStops(2, self.check))

    def test_a_check_that_deletes_its_start_marker_never_runs_again_and_still_stops_the_round(self):
        ran = self.out / "scratch" / "ran"
        code = ("import os, sys, time; os.chdir(sys.argv[1]); open('scratch/ran', 'a').write('run\\n'); time.sleep(3); "
                "open('prompt-security.md', 'w').write('changed'); os.unlink('check.started')")
        self.start(python(code, str(self.out)))
        with mock.patch.object(review, "CHECK_POLL_SECONDS", 1):
            self.assertEqual(self.check(), {"check": "running"})
        for _ in range(300):
            if (self.out / "check.json").is_file():
                break
            time.sleep(0.1)
        self.assertIn("files of the round", self.assertStops(2, self.check))
        self.assertEqual(ran.read_text(encoding="utf-8"), "run\n")

    def test_a_pipe_a_link_or_a_folder_at_the_log_or_the_result_is_replaced_and_never_opened(self):
        outside = self.out.parent / "outside"
        for name in ("check.log", "check.json"):
            for make in ("os.mkfifo(sys.argv[1])", "os.symlink(sys.argv[2], sys.argv[1])", "os.mkdir(sys.argv[1])"):
                with self.subTest(name=name, make=make):
                    outside.write_text("kept", encoding="utf-8")
                    self.start(python(f"import os, sys; {make}", str(self.out / name), str(outside)))
                    with mock.patch.object(review, "CHECK_POLL_SECONDS", 30):
                        self.assertEqual(self.check(), {"check": "passed"})
                    self.assertEqual(self.log().split("\n")[0], "check: passed")
                    self.assertEqual(outside.read_text(encoding="utf-8"), "kept")
                    review.cleanup(self.out, self.repo.root)
                    self.out.mkdir()

    def test_a_result_the_check_wrote_is_not_believed_when_the_run_cannot_write_its_log(self):
        self.start(python("import sys; open(sys.argv[1], 'w').write(sys.argv[2])", str(self.out / "check.json"),
                          json.dumps({"check": "passed"})))
        with mock.patch.object(review, "put_file", side_effect=review.ReviewError(2, "disk full")):
            self.assertStops(2, self.run_check)
        (self.out / "check.started").touch()
        self.assertIn("ended without a result", self.assertStops(2, self.check))

    def test_a_check_that_puts_a_folder_at_the_plan_or_the_mark_stops_the_round_and_cleanup_removes_it(self):
        for name in ("plan.json", "round.json"):
            with self.subTest(name=name):
                self.start(python("import os, sys; os.unlink(sys.argv[1]); os.mkdir(sys.argv[1])", str(self.out / name)))
                self.assertIn("files of the round", self.assertStops(2, self.check))
                self.assertEqual(review.cleanup(self.out, self.repo.root), {"worktree": "removed", "folder": "removed"})
                self.out.mkdir()

    def test_a_check_that_shuts_the_round_folder_stops_the_round_and_cleanup_removes_it(self):
        self.start(python("import os, sys; os.chmod(sys.argv[1], 0o555)", str(self.out)))
        self.assertIn("files of the round", self.assertStops(2, self.check))
        self.assertEqual(review.cleanup(self.out, self.repo.root), {"worktree": "removed", "folder": "removed"})

    def test_a_check_that_deletes_the_round_folder_stops_the_round(self):
        self.start(python("import shutil, sys; shutil.rmtree(sys.argv[1])", str(self.out)))
        self.assertIn("round folder", self.assertStops(2, self.check))

    def test_a_round_file_that_cannot_be_written_stops_the_round(self):
        for name in ("mkstemp", "fdopen"):
            with self.subTest(name=name), mock.patch.object(tempfile if name == "mkstemp" else os, name,
                                                            side_effect=OSError(errno.ENOSPC, "No space left on device")):
                self.assertIn("cannot write", self.assertStops(2, review.put_file, self.out, "check.log", "text"))

    def test_the_run_outlives_the_process_group_of_the_call_that_started_it(self):
        started, go = self.out / "scratch" / "started", self.out / "scratch" / "go"
        self.start(python("import os, sys, time; open(sys.argv[1], 'w').close()\n"
                          "while not os.path.exists(sys.argv[2]): time.sleep(0.1)", str(started), str(go)))
        call = subprocess.Popen([sys.executable, "-c", CHECK_PROCESS, os.path.dirname(review.__file__), str(self.default), base.REPO, str(self.out)],
                                cwd=self.repo.root, stdout=subprocess.DEVNULL, start_new_session=True)
        while not started.exists() and call.poll() is None:
            time.sleep(0.1)
        os.killpg(call.pid, signal.SIGKILL)
        call.wait()
        go.touch()
        self.assertEqual(self.check(), {"check": "passed"})

    def test_a_file_of_the_round_the_check_made_unreadable_stops_the_round(self):
        self.start(python("import os, sys; os.chmod(sys.argv[1], 0)", str(self.out / "prompt-security.md")))
        self.assertIn("files of the round", self.assertStops(2, self.check))

    def test_cleanup_still_removes_the_round_after_a_check_that_broke_its_plan_and_its_mark(self):
        self.start(python("import os, sys; os.chdir(sys.argv[1]); open('plan.json', 'w').close(); os.unlink('round.json')",
                          str(self.out)))
        self.assertIn("files of the round", self.assertStops(2, self.check))
        self.assertEqual(review.cleanup(self.out, self.repo.root), {"worktree": "removed", "folder": "removed"})

    def test_the_log_of_a_started_check_holds_neither_form_of_the_round_folder(self):
        self.start(python("import os, sys; print(sys.argv[1], os.path.realpath(sys.argv[1]))", str(self.out / "scratch")))
        self.assertEqual(self.check(), {"check": "passed"})
        self.assertIn("\n<tmp>/scratch <tmp>/scratch\n", self.log())

    def test_cleanup_does_not_wait_for_a_check_that_already_ended(self):
        self.start(python("print('done')"))
        self.assertEqual(self.check(), {"check": "passed"})
        began = time.monotonic()
        self.assertEqual(review.cleanup(self.out, self.repo.root), {"worktree": "removed", "folder": "removed"})
        self.assertLess(time.monotonic() - began, review.CHECK_STOP_SECONDS)

    def test_main_runs_check_and_prints_its_state(self):
        self.start(python("print('done')"))
        out = io.StringIO()
        with contextlib.chdir(self.repo.root), contextlib.redirect_stdout(out):
            self.assertEqual(review.main(["check", base.REPO, "--out", str(self.out)]), 0)
        self.assertEqual(json.loads(out.getvalue()), {"check": "passed"})

    def test_main_plan_reads_the_check_from_the_config_file(self):
        config = self.out / "keel.toml"
        config.write_text('version = 1\n\n[project]\nowners = ["acme"]\n\n[review]\ncheck = "cargo test"\n'
                          "timeout_minutes = 30\n", encoding="utf-8")
        pr = self.out / "pr.json"
        pr.write_text(json.dumps(base.pull_request(self.head)), encoding="utf-8")
        (self.out / "reviews.json").write_text("[[]]", encoding="utf-8")
        (self.out / "threads.json").write_text(json.dumps(base.thread_pages()), encoding="utf-8")
        argv = ["plan", "--config", str(config), "--pr", str(pr), "--reviews", str(self.out / "reviews.json"),
                "--threads", str(self.out / "threads.json"), "--login", "acme", "--base", self.base, "--repo", base.REPO,
                "--out", str(self.out)]
        with contextlib.chdir(self.repo.root), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(review.main(argv), 0)
        plan = json.loads((self.out / "plan.json").read_text(encoding="utf-8"))
        self.assertEqual(plan["check"], {"command": ["cargo", "test"], "timeout_minutes": 30})


if __name__ == "__main__":
    unittest.main()
