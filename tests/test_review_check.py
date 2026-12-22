"""Tests for the project's check in skills/review/review.py: one run per reviewed commit, its log shared by every seat."""

import contextlib
import io
import json
import os
import shlex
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


def gone(pid):
    """Tell whether the process pid ends within 5 seconds."""
    for _ in range(50):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        time.sleep(0.1)
    return False


class CheckCase(base.ReviewCase):
    """A round folder that cleanup accepts, with a head worktree and a planned check."""

    def setUp(self):
        super().setUp()
        self.out = Path(tempfile.gettempdir()) / "tmp.RoundC"
        self.out.mkdir()

    def start(self, check=None, minutes=None, at=None):
        """Plan a round whose config holds check, add the head worktree at the planned head or at, and return the plan."""
        table = {"check": check, **({"timeout_minutes": minutes} if minutes else {})}
        review.mark_round(self.out)
        plan = self.plan(config={**base.CONFIG, **({"review": table} if check else {})})
        self.repo.git("worktree", "add", "-q", "--detach", str(self.out / "head"), at or plan["head"])
        return plan

    def set_timeout(self, minutes):
        """Set the planned check's timeout to minutes, which may be a part of one."""
        plan = json.loads((self.out / "plan.json").read_text(encoding="utf-8"))
        plan["check"]["timeout_minutes"] = minutes
        (self.out / "plan.json").write_text(json.dumps(plan), encoding="utf-8")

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
        self.assertEqual(review.run_check(self.out), {"check": "passed"})
        self.assertEqual(self.result(), {"check": "passed"})
        lines = self.log().split("\n")
        self.assertEqual(lines[0], "check: passed")
        self.assertEqual(lines[1], f"command: {command}")
        self.assertEqual(lines[2], f"commit: {plan['head']}")
        self.assertEqual(lines[3:], ["", "all good", ""])

    def test_a_failing_check_records_its_exit_code_and_both_streams(self):
        self.start(python("import sys; print('out'); print('err', file=sys.stderr); sys.exit(3)"))
        self.assertEqual(review.run_check(self.out), {"check": "failed"})
        self.assertEqual(self.log().split("\n")[0], "check: failed (exit code 3)")
        self.assertIn("out\n", self.log())
        self.assertIn("err\n", self.log())

    def test_the_check_runs_in_the_head_checkout_with_no_input(self):
        self.start(python("import sys; print(open('src/acme.py').read(), repr(sys.stdin.read()))"))
        review.run_check(self.out)
        self.assertIn("a = 2\n ''\n", self.log())

    def test_the_log_never_holds_the_round_folder(self):
        self.start(python("import os, sys; print(os.getcwd(), sys.argv[1])", str(self.out / "scratch")))
        review.run_check(self.out)
        text = self.log()
        self.assertNotIn(str(self.out), text)
        self.assertNotIn(os.path.realpath(self.out), text)
        self.assertIn("\n. <tmp>/scratch\n", text)

    def test_a_check_over_its_timeout_is_killed_with_everything_it_started(self):
        pid_file = self.out / "scratch" / "child.pid"
        code = ("import subprocess, sys, time; child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']); "
                "open(sys.argv[1], 'w').write(str(child.pid)); print('started', flush=True); time.sleep(60)")
        self.start(python(code, str(pid_file)))
        self.set_timeout(0.02)
        began = time.monotonic()
        self.assertEqual(review.run_check(self.out), {"check": "timed_out"})
        self.assertLess(time.monotonic() - began, 20)
        self.assertEqual(self.log().split("\n")[0], "check: timed out after 0.02 minutes")
        self.assertIn("started\n", self.log())
        self.assertTrue(gone(int(pid_file.read_text(encoding="utf-8"))))

    def test_a_process_the_check_leaves_running_ends_with_it(self):
        pid_file = self.out / "scratch" / "child.pid"
        code = ("import subprocess, sys; child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']); "
                "open(sys.argv[1], 'w').write(str(child.pid))")
        self.start(python(code, str(pid_file)))
        began = time.monotonic()
        self.assertEqual(review.run_check(self.out), {"check": "passed"})
        self.assertLess(time.monotonic() - began, 20)
        self.assertTrue(gone(int(pid_file.read_text(encoding="utf-8"))))

    def test_the_log_keeps_only_the_first_and_last_bytes_of_a_long_output(self):
        self.start(python("import sys; sys.stdout.write('first\\n' + 'x' * 1_000_000 + '\\nlast\\n')"))
        with mock.patch.object(review, "CHECK_LOG_HEAD", 100), mock.patch.object(review, "CHECK_LOG_TAIL", 200):
            self.assertEqual(review.run_check(self.out), {"check": "passed"})
        text = self.log()
        self.assertLess(len(text), 1000)
        self.assertIn("\n\nfirst\nxxx", text)
        self.assertTrue(text.endswith("xxx\nlast\n"))
        self.assertIn(f"\n[{1_000_000 + 12 - 300} bytes left out]\n", text)

    def test_a_long_output_cut_inside_a_path_still_holds_no_part_of_the_round_folder(self):
        self.start(python("import os, sys; print((os.getcwd() + ' ' + sys.argv[1] + ' ') * 400)", str(self.out)))
        with mock.patch.object(review, "CHECK_LOG_HEAD", 1001), mock.patch.object(review, "CHECK_LOG_TAIL", 1003):
            review.run_check(self.out)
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

    def test_a_command_that_cannot_start_is_recorded_without_a_local_path(self):
        self.start("keel-no-such-command --flag")
        self.assertEqual(review.run_check(self.out), {"check": "not_started"})
        text = self.log()
        self.assertEqual(text.split("\n")[0], "check: could not start (No such file or directory)")
        self.assertNotIn(str(self.out), text)

    def test_output_that_is_not_utf8_is_still_logged(self):
        self.start(python("import sys; sys.stdout.buffer.write(b'caf\\xe9\\n')"))
        review.run_check(self.out)
        self.assertIn("caf\ufffd\n", self.log())


class Check(CheckCase):
    def test_no_planned_check_starts_nothing(self):
        self.start()
        self.assertEqual(review.check(self.out), {"check": "none"})
        self.assertEqual(sorted(path.name for path in self.out.glob("check*")), [])

    def test_the_check_runs_once_however_often_the_command_is_called(self):
        counter = self.out / "scratch" / "runs"
        self.start(python("import sys; open(sys.argv[1], 'a').write('run\\n')", str(counter)))
        self.assertEqual(review.check(self.out), {"check": "passed"})
        self.assertEqual(review.check(self.out), {"check": "passed"})
        self.assertEqual(counter.read_text(encoding="utf-8"), "run\n")
        self.assertEqual(self.log().split("\n")[0], "check: passed")

    def test_a_head_checkout_at_another_commit_is_refused_and_nothing_runs(self):
        ran = self.out / "scratch" / "ran"
        self.start(python("import sys; open(sys.argv[1], 'w')", str(ran)), at=self.base)
        self.assertIn("planned head", self.assertStops(2, review.check, self.out))
        self.assertFalse(ran.exists())
        self.assertFalse((self.out / "check.started").exists())

    def test_a_missing_or_linked_head_checkout_is_refused(self):
        review.mark_round(self.out)
        self.plan(config={**base.CONFIG, "review": {"check": "true"}})
        self.assertIn("head checkout", self.assertStops(2, review.check, self.out))
        (self.out / "head").symlink_to(self.repo.root)
        self.assertIn("head checkout", self.assertStops(2, review.check, self.out))
        self.assertFalse((self.out / "check.started").exists())

    def test_a_check_still_running_says_so_and_cleanup_stops_it(self):
        pid_file = self.out / "scratch" / "check.pid"
        self.start(python("import os, sys, time; open(sys.argv[1], 'w').write(str(os.getpid())); time.sleep(60)",
                          str(pid_file)))
        with mock.patch.object(review, "CHECK_POLL_SECONDS", 2):
            self.assertEqual(review.check(self.out), {"check": "running"})
            self.assertEqual(review.check(self.out), {"check": "running"})
        pid = int(pid_file.read_text(encoding="utf-8"))
        self.assertEqual(review.cleanup(self.out, self.repo.root), {"worktree": "removed", "folder": "removed"})
        self.assertTrue(gone(pid))
        self.assertFalse(self.out.exists())

    def test_a_check_whose_run_ended_with_no_result_is_reported_at_once_and_never_waited_for_again(self):
        self.start("true")
        (self.out / "check.started").touch()
        began = time.monotonic()
        self.assertEqual(review.check(self.out), {"check": "no_result"})
        self.assertLess(time.monotonic() - began, 5)
        self.assertEqual(self.log().split("\n")[0], "check: no result (its run ended without one)")
        self.assertEqual(review.check(self.out), {"check": "no_result"})

    def test_a_result_the_check_wrote_itself_is_not_believed_while_it_runs(self):
        forged = json.dumps({"check": "passed"})
        self.start(python("import sys, time; open(sys.argv[1], 'w').write(sys.argv[2]); time.sleep(3); sys.exit(1)",
                          str(self.out / "check.json"), forged))
        self.assertEqual(review.check(self.out), {"check": "failed"})
        self.assertEqual(self.log().split("\n")[0], "check: failed (exit code 1)")

    def test_a_check_that_changes_a_file_of_the_round_stops_the_round(self):
        for name, mode in (("prompt-security.md", "w"), ("plan.json", "a"), ("diff.patch", "a"), ("prompt-new.md", "w")):
            with self.subTest(name=name):
                self.start(python("import sys; open(sys.argv[1], sys.argv[2]).write(' ')", str(self.out / name), mode))
                self.assertIn("files of the round", self.assertStops(2, review.check, self.out))
                self.assertIn("files of the round", self.assertStops(2, review.check, self.out))
                self.assertEqual(self.log().split("\n")[0], "check: changed the files of the round, so the round stops")
                review.cleanup(self.out, self.repo.root)
                self.out.mkdir()

    def test_a_named_pipe_the_check_leaves_in_the_round_folder_stops_the_round_and_never_hangs_it(self):
        self.start(python("import os, sys; os.mkfifo(sys.argv[1])", str(self.out / "pipe")))
        with mock.patch.object(review, "CHECK_POLL_SECONDS", 30):
            self.assertIn("files of the round", self.assertStops(2, review.check, self.out))

    def test_a_check_that_replaces_its_start_marker_is_still_waited_for_and_its_result_is_not_believed(self):
        code = ("import os, sys, time; os.chdir(sys.argv[1]); open('prompt-security.md', 'w').write('changed'); "
                "open('check.json', 'w').write(sys.argv[2]); open('new', 'w').close(); os.replace('new', 'check.started'); "
                "time.sleep(3); sys.exit(1)")
        self.start(python(code, str(self.out), json.dumps({"check": "passed"})))
        self.assertIn("files of the round", self.assertStops(2, review.check, self.out))

    def test_a_check_that_deletes_its_start_marker_never_runs_again_and_still_stops_the_round(self):
        ran = self.out / "scratch" / "ran"
        code = ("import os, sys, time; os.chdir(sys.argv[1]); open('scratch/ran', 'a').write('run\\n'); time.sleep(3); "
                "open('prompt-security.md', 'w').write('changed'); os.unlink('check.started')")
        self.start(python(code, str(self.out)))
        with mock.patch.object(review, "CHECK_POLL_SECONDS", 1):
            self.assertEqual(review.check(self.out), {"check": "running"})
        for _ in range(300):
            if (self.out / "check.json").is_file():
                break
            time.sleep(0.1)
        self.assertIn("files of the round", self.assertStops(2, review.check, self.out))
        self.assertEqual(ran.read_text(encoding="utf-8"), "run\n")

    def test_a_named_pipe_or_link_at_the_log_or_the_result_is_replaced_and_never_opened(self):
        outside = self.out.parent / "outside"
        for name in ("check.log", "check.json"):
            for make in ("os.mkfifo(sys.argv[1])", "os.symlink(sys.argv[2], sys.argv[1])"):
                with self.subTest(name=name, make=make):
                    outside.write_text("kept", encoding="utf-8")
                    self.start(python(f"import os, sys; {make}", str(self.out / name), str(outside)))
                    with mock.patch.object(review, "CHECK_POLL_SECONDS", 30):
                        self.assertEqual(review.check(self.out), {"check": "passed"})
                    self.assertEqual(self.log().split("\n")[0], "check: passed")
                    self.assertEqual(outside.read_text(encoding="utf-8"), "kept")
                    review.cleanup(self.out, self.repo.root)
                    self.out.mkdir()

    def test_a_folder_at_the_log_or_the_result_stops_the_round(self):
        for name in ("check.log", "check.json"):
            with self.subTest(name=name):
                self.start(python("import os, sys; os.mkdir(sys.argv[1])", str(self.out / name)))
                self.assertIn("cannot write", self.assertStops(2, review.check, self.out))
                review.cleanup(self.out, self.repo.root)
                self.out.mkdir()

    def test_an_unreadable_file_the_check_leaves_in_the_round_folder_stops_the_round(self):
        self.start(python("import os, sys; open(sys.argv[1], 'w').close(); os.chmod(sys.argv[1], 0)", str(self.out / "shut")))
        self.assertIn("files of the round", self.assertStops(2, review.check, self.out))

    def test_cleanup_still_removes_the_round_after_a_check_that_broke_its_plan_and_its_mark(self):
        self.start(python("import os, sys; os.chdir(sys.argv[1]); open('plan.json', 'w').close(); os.unlink('round.json')",
                          str(self.out)))
        self.assertIn("files of the round", self.assertStops(2, review.check, self.out))
        self.assertEqual(review.cleanup(self.out, self.repo.root), {"worktree": "removed", "folder": "removed"})

    def test_the_log_of_a_started_check_holds_neither_form_of_the_round_folder(self):
        self.start(python("import os, sys; print(sys.argv[1], os.path.realpath(sys.argv[1]))", str(self.out / "scratch")))
        self.assertEqual(review.check(self.out), {"check": "passed"})
        self.assertIn("\n<tmp>/scratch <tmp>/scratch\n", self.log())

    def test_cleanup_does_not_wait_for_a_check_that_already_ended(self):
        self.start(python("print('done')"))
        self.assertEqual(review.check(self.out), {"check": "passed"})
        began = time.monotonic()
        self.assertEqual(review.cleanup(self.out, self.repo.root), {"worktree": "removed", "folder": "removed"})
        self.assertLess(time.monotonic() - began, review.CHECK_STOP_SECONDS)

    def test_main_runs_check_and_prints_its_state(self):
        self.start(python("print('done')"))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(review.main(["check", "--out", str(self.out)]), 0)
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
