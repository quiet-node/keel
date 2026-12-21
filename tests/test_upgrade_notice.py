"""Tests for the SessionStart hook that points a session at /keel:upgrade, with GitHub and the clock faked."""

import contextlib
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "hooks" / "upgrade_notice.py"
sys.path.insert(0, str(ROOT / "skills" / "upgrade"))

import upgrade  # noqa: E402

PIN, RELEASE, OTHER = "1" * 40, "2" * 40, "3" * 40
API = "https://api.github.com/repos/quiet-node/keel/"
KEEL_SOURCE = {"source": "github", "repo": "quiet-node/keel"}


def load_hook():
    """Return the hook script loaded as a module."""
    spec = importlib.util.spec_from_file_location("upgrade_notice", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def settings_text(ref=PIN, source=None):
    """Return .claude/settings.json text pinning Keel at ref, from source when given."""
    return json.dumps({"extraKnownMarketplaces": {"keel": {"source": {**(source or KEEL_SOURCE), "ref": ref}}}})


def snapshot(root):
    """Return every path under root with its bytes."""
    return {path: path.read_bytes() if path.is_file() else None for path in sorted(root.rglob("*"))}


def http_error(url, code):
    """Return the HTTPError GitHub's API raises for url with code, its empty body already closed so it never warns."""
    error = urllib.error.HTTPError(url, code, "GitHub error", {}, io.BytesIO(b""))
    error.close()
    return error


class Clock:
    """A fake clock: time() is the wall clock, monotonic() the clock the request budget runs on."""

    def __init__(self):
        self.wall = 1_800_000_000.0
        self.mono = 100.0

    def time(self):
        """Return the fake wall clock."""
        return self.wall

    def monotonic(self):
        """Return the fake monotonic clock."""
        return self.mono


class Network:
    """A fake urlopen that answers each URL from answers, an exception to raise or JSON to return, and records every request."""

    def __init__(self, answers, clock, cost=0.0):
        self.answers, self.clock, self.cost = answers, clock, cost
        self.asked = []

    def __call__(self, request, timeout):
        """Record the request and its timeout, advance the monotonic clock by cost, and answer."""
        self.asked.append((request.full_url, timeout, dict(request.header_items())))
        self.clock.mono += self.cost
        answer = self.answers.get(request.full_url) or http_error(request.full_url, 404)
        if isinstance(answer, BaseException):
            raise answer
        return io.BytesIO(answer if isinstance(answer, bytes) else json.dumps(answer).encode())


class NoticeCase(unittest.TestCase):
    """A checkout pinned at PIN, an installed Keel, and GitHub answering that the pin's tree is the installed one."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.project, self.plugin, self.data = self.tmp / "project", self.tmp / "plugin", self.tmp / "data"
        (self.project / ".claude").mkdir(parents=True)
        (self.project / ".claude" / "settings.json").write_text(settings_text(), encoding="utf-8")
        (self.plugin / "hooks").mkdir(parents=True)
        (self.plugin / "hooks" / "upgrade_notice.py").write_text("print('keel')\n", encoding="utf-8")
        self.tree = upgrade.plugin_tree(self.plugin)
        self.hook = load_hook()
        self.clock = Clock()
        self.answers = {
            f"{API}git/commits/{PIN}": {"sha": PIN, "tree": {"sha": self.tree}},
            f"{API}releases/latest": {"tag_name": "v0.3.0"},
            f"{API}git/ref/tags/v0.3.0": {"object": {"type": "commit", "sha": RELEASE}},
            f"{API}compare/{PIN}...{RELEASE}?per_page=1": {"status": "ahead"},
        }
        self.env = {"CLAUDE_PROJECT_DIR": str(self.project), "CLAUDE_PLUGIN_ROOT": str(self.plugin), "CLAUDE_PLUGIN_DATA": str(self.data)}

    def run_hook(self, cost=0.0, env=None, stdin="{}"):
        """Run the hook in this process; return (stdout, stderr, the network)."""
        network = Network(self.answers, self.clock, cost)
        out, err = io.StringIO(), io.StringIO()
        with (
            mock.patch.dict(os.environ, env if env is not None else self.env, clear=True),
            mock.patch.object(self.hook.urllib.request, "urlopen", network),
            mock.patch.object(self.hook, "time", self.clock, create=True),
            mock.patch.object(sys, "stdin", io.StringIO(stdin)),
            contextlib.redirect_stdout(out),
            contextlib.redirect_stderr(err),
        ):
            self.hook.main()
        return out.getvalue(), err.getvalue(), network

    def line(self, **kwargs):
        """Run the hook and return the one line it adds to the session's context, or None when it prints nothing."""
        out, err, _ = self.run_hook(**kwargs)
        self.assertEqual(err, "")
        if not out:
            return None
        output = json.loads(out)["hookSpecificOutput"]
        self.assertEqual(output["hookEventName"], "SessionStart")
        self.assertNotIn("\n", output["additionalContext"])
        return output["additionalContext"]


class InstalledTest(NoticeCase):
    def setUp(self):
        super().setUp()
        self.answers[f"{API}git/commits/{PIN}"] = {"sha": PIN, "tree": {"sha": OTHER}}

    def test_names_the_pin_when_the_installed_keel_is_not_the_pins_tree(self):
        self.assertEqual(self.line(), "This project uses Keel 1111111. Run /keel:upgrade.")

    def test_asks_github_unauthenticated_for_the_pins_commit(self):
        _, _, network = self.run_hook()
        url, _, headers = network.asked[0]
        self.assertEqual(url, f"{API}git/commits/{PIN}")
        self.assertNotIn("Authorization", headers)

    def test_reads_the_project_from_the_hook_input_cwd_without_claude_project_dir(self):
        env = {key: value for key, value in self.env.items() if key != "CLAUDE_PROJECT_DIR"}
        self.assertEqual(self.line(env=env, stdin=json.dumps({"cwd": str(self.project)})), "This project uses Keel 1111111. Run /keel:upgrade.")

    def test_writes_nothing_into_the_project_or_the_plugin_root(self):
        before = snapshot(self.project), snapshot(self.plugin)
        self.run_hook()
        self.assertEqual((snapshot(self.project), snapshot(self.plugin)), before)

    def test_is_silent_and_asks_nothing_when_the_checkout_pins_no_keel_commit(self):
        settings = self.project / ".claude" / "settings.json"
        for text in (None, "{not json", "[]", "{}", settings_text("main"), settings_text(PIN[:7]), settings_text(PIN, {"source": "github", "repo": "evil/keel"})):
            with self.subTest(text=text):
                if text is None:
                    settings.unlink(missing_ok=True)
                else:
                    settings.write_text(text, encoding="utf-8")
                out, err, network = self.run_hook()
                self.assertEqual((out, err, network.asked), ("", "", []))

    def test_is_silent_when_github_fails_or_answers_nonsense(self):
        url = f"{API}git/commits/{PIN}"
        for answer in (
            urllib.error.URLError("offline"),
            TimeoutError("timed out"),
            http_error(url, 403),
            b"not json",
            {"tree": {"sha": "../../etc"}},
            {"tree": "x"},
            [],
        ):
            with self.subTest(answer=answer):
                self.answers[url] = answer
                self.assertIsNone(self.line())

    def test_is_silent_without_a_plugin_root_or_a_project(self):
        for missing in ("CLAUDE_PLUGIN_ROOT", "CLAUDE_PROJECT_DIR"):
            with self.subTest(missing=missing):
                env = {key: value for key, value in self.env.items() if key != missing}
                self.assertIsNone(self.line(env=env, stdin="not json"))


class ReleaseTest(NoticeCase):
    def test_names_the_newest_release_when_it_is_ahead_of_the_pin(self):
        self.assertEqual(self.line(), "Keel v0.3.0 is out. Run /keel:upgrade.")

    def test_peels_an_annotated_tag_to_its_commit(self):
        self.answers[f"{API}git/ref/tags/v0.3.0"] = {"object": {"type": "tag", "sha": OTHER}}
        self.answers[f"{API}git/tags/{OTHER}"] = {"object": {"type": "commit", "sha": RELEASE}}
        self.assertEqual(self.line(), "Keel v0.3.0 is out. Run /keel:upgrade.")

    def test_is_silent_unless_the_release_is_ahead_of_the_pin(self):
        for status in ("identical", "behind", "diverged", "sideways"):
            with self.subTest(status=status):
                self.answers[f"{API}compare/{PIN}...{RELEASE}?per_page=1"] = {"status": status}
                self.assertIsNone(self.line())

    def test_is_silent_and_puts_no_unsafe_tag_or_hash_in_a_url(self):
        for latest, ref in (
            ({"tag_name": "../../x"}, None),
            ({"tag_name": "v0.3.0/.."}, None),
            ({"tag_name": "v0.3.0..x"}, None),
            ({"tag_name": 3}, None),
            ({"tag_name": "v0.3.0"}, {"object": {"type": "commit", "sha": "main"}}),
            ({"tag_name": "v0.3.0"}, {"object": {"type": "tag", "sha": "../x"}}),
            ({"tag_name": "v0.3.0"}, {"object": {"type": "tree", "sha": RELEASE}}),
        ):
            with self.subTest(latest=latest, ref=ref):
                self.answers[f"{API}releases/latest"] = latest
                if ref:
                    self.answers[f"{API}git/ref/tags/v0.3.0"] = ref
                out, err, network = self.run_hook()
                self.assertEqual((out, err), ("", ""))
                safe = {f"{API}git/commits/{PIN}", f"{API}releases/latest", f"{API}git/ref/tags/v0.3.0"}
                self.assertLessEqual({url for url, _, _ in network.asked}, safe)

    def test_the_installed_notice_wins_and_asks_nothing_about_releases(self):
        self.answers[f"{API}git/commits/{PIN}"] = {"sha": PIN, "tree": {"sha": OTHER}}
        out, _, network = self.run_hook()
        self.assertEqual(json.loads(out)["hookSpecificOutput"]["additionalContext"], "This project uses Keel 1111111. Run /keel:upgrade.")
        self.assertEqual([url for url, _, _ in network.asked], [f"{API}git/commits/{PIN}"])


class CallerTest(NoticeCase):
    def write_caller(self, text):
        """Write text as the checkout's caller of Keel's pr-check workflow."""
        caller = self.project / upgrade.CALLER
        caller.parent.mkdir(parents=True, exist_ok=True)
        caller.write_text(text, encoding="utf-8")

    def uses(self, ref, workflow=upgrade.KEEL_WORKFLOW):
        """Return a caller text that calls workflow at ref."""
        return f"jobs:\n  check:\n    uses: {workflow}@{ref}\n"

    def test_says_the_two_pins_differ_before_any_other_line_and_asks_github_nothing(self):
        for tree in (self.tree, OTHER):
            with self.subTest(tree=tree):
                self.answers[f"{API}git/commits/{PIN}"] = {"sha": PIN, "tree": {"sha": tree}}
                self.write_caller(self.uses(OTHER))
                out, err, network = self.run_hook()
                self.assertEqual(json.loads(out)["hookSpecificOutput"]["additionalContext"], "This project's two Keel pins differ. Run /keel:upgrade.")
                self.assertEqual((err, network.asked), ("", []))

    def test_behaves_as_without_a_caller_when_the_caller_pins_the_settings_commit(self):
        self.write_caller(self.uses(PIN))
        self.assertEqual(self.line(), "Keel v0.3.0 is out. Run /keel:upgrade.")

    def test_is_silent_and_asks_nothing_when_the_caller_cannot_be_read_as_one_full_pin(self):
        for text in ("", "jobs: {}\n", self.uses(PIN[:7]), self.uses("main"), self.uses(OTHER, "evil/keel/.github/workflows/pr-check.yml"), self.uses(PIN) + self.uses(OTHER), b"\xff\xfe"):
            with self.subTest(text=text):
                caller = self.project / upgrade.CALLER
                caller.parent.mkdir(parents=True, exist_ok=True)
                caller.write_bytes(text if isinstance(text, bytes) else text.encode())
                out, err, network = self.run_hook()
                self.assertEqual((out, err, network.asked), ("", "", []))


class CacheTest(NoticeCase):
    def setUp(self):
        super().setUp()
        self.cache = self.data / "upgrade-notice.json"

    def urls(self):
        """Run the hook, check it names the release, and return the URLs it asked."""
        out, err, network = self.run_hook()
        self.assertEqual((json.loads(out)["hookSpecificOutput"]["additionalContext"], err), ("Keel v0.3.0 is out. Run /keel:upgrade.", ""))
        return [url for url, _, _ in network.asked]

    def test_a_second_run_within_a_day_asks_github_nothing(self):
        self.assertEqual(len(self.urls()), 4)
        self.clock.wall += 24 * 60 * 60 - 1
        self.assertEqual(self.urls(), [])

    def test_the_release_expires_after_a_day_but_a_tree_and_a_compare_never_do(self):
        self.urls()
        self.clock.wall += 24 * 60 * 60
        self.assertEqual(self.urls(), [f"{API}releases/latest", f"{API}git/ref/tags/v0.3.0"])
        self.clock.wall += 400 * 24 * 60 * 60
        self.assertEqual(self.urls(), [f"{API}releases/latest", f"{API}git/ref/tags/v0.3.0"])

    def test_a_release_cached_in_the_future_is_asked_again(self):
        self.urls()
        self.clock.wall -= 60
        self.assertEqual(self.urls(), [f"{API}releases/latest", f"{API}git/ref/tags/v0.3.0"])

    def test_a_cache_that_cannot_be_written_still_lets_the_line_through(self):
        self.data.write_text("not a folder", encoding="utf-8")
        self.assertEqual(self.line(), "Keel v0.3.0 is out. Run /keel:upgrade.")

    def test_without_claude_plugin_data_every_run_asks_and_nothing_is_written(self):
        env = {key: value for key, value in self.env.items() if key != "CLAUDE_PLUGIN_DATA"}
        for _ in range(2):
            out, _, network = self.run_hook(env=env)
            self.assertEqual((json.loads(out)["hookSpecificOutput"]["additionalContext"], len(network.asked)), ("Keel v0.3.0 is out. Run /keel:upgrade.", 4))
        self.assertEqual(sorted(path.name for path in self.tmp.iterdir()), ["plugin", "project"])

    def test_a_corrupt_cache_is_ignored_and_rewritten(self):
        self.data.mkdir()
        for corrupt in (b"\x00not json", b"[]", b'{"release": "x"}', b"{" + b" " * (1 << 21) + b"}"):
            with self.subTest(corrupt=corrupt[:16]):
                self.cache.write_bytes(corrupt)
                self.assertEqual(len(self.urls()), 4)
                self.assertEqual(self.urls(), [])

    def test_a_cached_value_that_fails_its_check_is_asked_again(self):
        self.urls()
        cache = json.loads(self.cache.read_text(encoding="utf-8"))
        bad = {key: ("../x" if isinstance(value, str) else [value[0], "../x", value[2]]) for key, value in cache.items()}
        self.cache.write_text(json.dumps(bad), encoding="utf-8")
        self.assertEqual(len(self.urls()), 4)
        self.assertEqual(json.loads(self.cache.read_text(encoding="utf-8")), cache)

    def test_the_cache_keeps_a_bounded_number_of_entries(self):
        self.data.mkdir()
        self.cache.write_text(json.dumps({f"tree {index:040x}": "a" * 40 for index in range(500)}), encoding="utf-8")
        self.urls()
        cache = json.loads(self.cache.read_text(encoding="utf-8"))
        self.assertLessEqual(len(cache), 32)
        self.assertLess(self.cache.stat().st_size, 1 << 13)
        self.assertEqual(self.urls(), [])

    def test_an_answer_over_the_cap_for_the_pins_commit_prints_nothing_and_writes_no_cache(self):
        answer = json.dumps({"tree": {"sha": self.tree}}).encode()
        self.answers[f"{API}git/commits/{PIN}"] = answer + b" " * (self.hook.CAP + 1 - len(answer))
        out, err, _ = self.run_hook()
        self.assertEqual((out, err), ("", ""))
        self.assertFalse(self.data.exists())

    def test_a_refreshed_expired_release_is_the_newest_entry_of_a_full_cache(self):
        self.data.mkdir()
        stale = {"release": [self.clock.wall - 2 * 24 * 60 * 60, "v0.2.0", OTHER]}
        stale.update({f"tree {index:040x}": "a" * 40 for index in range(self.hook.KEPT - 1)})
        self.cache.write_text(json.dumps(stale), encoding="utf-8")
        self.urls()
        saved = json.loads(self.cache.read_text(encoding="utf-8"))
        self.assertEqual((len(saved), list(saved)[-1], saved["release"]), (self.hook.KEPT, f"compare {PIN}...{RELEASE}", [self.clock.wall, "v0.3.0", RELEASE]))

    def test_the_cache_is_written_whole_or_not_at_all(self):
        self.urls()
        self.clock.wall += 24 * 60 * 60
        before = self.cache.read_bytes()
        with mock.patch.object(self.hook.os, "replace", side_effect=OSError("disk full")):
            out, err, _ = self.run_hook()
        self.assertEqual((json.loads(out)["hookSpecificOutput"]["additionalContext"], err), ("Keel v0.3.0 is out. Run /keel:upgrade.", ""))
        self.assertEqual(self.cache.read_bytes(), before)
        self.assertEqual([path.name for path in self.data.iterdir()], [self.cache.name])


class BudgetTest(NoticeCase):
    def test_each_request_may_take_only_the_time_left_of_2_seconds(self):
        out, _, network = self.run_hook(cost=0.5)
        self.assertEqual(json.loads(out)["hookSpecificOutput"]["additionalContext"], "Keel v0.3.0 is out. Run /keel:upgrade.")
        self.assertEqual([round(timeout, 6) for _, timeout, _ in network.asked], [2.0, 1.5, 1.0, 0.5])

    def test_no_request_starts_after_2_seconds_and_what_was_answered_stays_cached(self):
        out, err, network = self.run_hook(cost=0.7)
        self.assertEqual((out, err, len(network.asked)), ("", "", 3))
        out, _, network = self.run_hook()
        self.assertEqual(json.loads(out)["hookSpecificOutput"]["additionalContext"], "Keel v0.3.0 is out. Run /keel:upgrade.")
        self.assertEqual([url for url, _, _ in network.asked], [f"{API}compare/{PIN}...{RELEASE}?per_page=1"])

    def test_a_request_that_hangs_past_the_budget_leaves_the_session_silent_and_the_cache_unwritten(self):
        released = threading.Event()
        self.addCleanup(released.set)

        def hang(network, request, timeout):
            """Block as a DNS lookup that never answers does, until the test ends."""
            released.wait(30)
            raise urllib.error.URLError("released")

        started = time.monotonic()
        with mock.patch.object(self.hook, "BUDGET", 0.05), mock.patch.object(Network, "__call__", hang):
            out, err, _ = self.run_hook()
        self.assertEqual((out, err), ("", ""))
        self.assertLess(time.monotonic() - started, 5)
        self.assertFalse(self.data.exists())


    def test_a_run_cut_short_by_the_budget_leaves_no_temporary_directory_of_the_hook(self):
        scratch = self.tmp / "scratch"
        scratch.mkdir()
        real_git = upgrade.git

        def slow_git(*args, **kwargs):
            """Run git after a pause longer than the budget, as a large plugin root does."""
            time.sleep(0.3)
            return real_git(*args, **kwargs)

        with mock.patch.object(self.hook, "BUDGET", 0.05), mock.patch.object(upgrade, "git", slow_git), mock.patch.object(tempfile, "tempdir", str(scratch)):
            self.run_hook()
        self.assertEqual(list(scratch.iterdir()), [])


class ScriptTest(unittest.TestCase):
    def test_exits_0_silently_and_writes_no_bytecode_as_a_command(self):
        with tempfile.TemporaryDirectory() as tmp:
            prefix = Path(tmp) / "pycache"
            env = {"PATH": os.environ.get("PATH", os.defpath), "PYTHONPYCACHEPREFIX": str(prefix), "CLAUDE_PROJECT_DIR": tmp, "CLAUDE_PLUGIN_ROOT": str(ROOT)}
            done = subprocess.run([sys.executable, str(SCRIPT)], input="{}", capture_output=True, text=True, env=env, timeout=30)
            self.assertEqual((done.returncode, done.stdout, done.stderr), (0, "", ""))
            self.assertFalse((prefix / ROOT.relative_to(ROOT.anchor)).exists(), "importing upgrade.py writes no bytecode of Keel")

    def test_exits_0_silently_when_upgrade_py_cannot_be_imported(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp) / "hooks" / "upgrade_notice.py"
            script.parent.mkdir()
            shutil.copyfile(SCRIPT, script)
            env = {"PATH": os.environ.get("PATH", os.defpath), "CLAUDE_PROJECT_DIR": tmp, "CLAUDE_PLUGIN_ROOT": tmp}
            done = subprocess.run([sys.executable, str(script)], input="{}", capture_output=True, text=True, env=env, timeout=30)
            self.assertEqual((done.returncode, done.stdout, done.stderr), (0, "", ""))


class DocsTest(unittest.TestCase):
    def test_docstrings_say_a_cache_write_failure_does_not_silence_the_line(self):
        module = load_hook()
        for name, doc in (("module", module.__doc__), ("main", module.main.__doc__)):
            text = " ".join(doc.split())
            with self.subTest(doc=name):
                self.assertIn("a cache that cannot be written does not silence the line", text)
                self.assertNotIn("on any failure,", text)
                self.assertNotIn("on any failure or", text)


if __name__ == "__main__":
    unittest.main()
