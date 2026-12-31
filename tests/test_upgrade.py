"""Tests for skills/upgrade/upgrade.py with gh and claude stubbed and git run on temp repositories."""

import contextlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "skills" / "upgrade"))
sys.path.insert(0, str(ROOT / "skills" / "setup"))
sys.path.insert(0, str(ROOT / "skills" / "ticket"))
sys.path.insert(0, str(ROOT / "shared"))

import check_commit_title  # noqa: E402
import check_layout  # noqa: E402
import keel_config  # noqa: E402
import project_files  # noqa: E402
import setup  # noqa: E402
import ticket_sections  # noqa: E402
import upgrade  # noqa: E402

from tests.test_keel_config import TO_FORMAT_2, future_schema, migrations_with, step  # noqa: E402
from tests.test_setup import NOT_FOUND, REPO, FakeGh, SetupCase, contents, ok, repo  # noqa: E402

KEEL = "quiet-node/keel"
# Keel's main runs V1, V2, V3 in that order; OFF forks from V1 and is on no branch of main.
V1, V2, V3, OFF = "1" * 40, "2" * 40, "3" * 40, "4" * 40
MAIN = [V1, V2, V3]
TREES = {V1: "a" * 40, V2: "b" * 40, V3: "c" * 40, OFF: "d" * 40}
TEMPLATE = (ROOT / "skills" / "pr-check" / "keel-pr-check.yml").read_text(encoding="utf-8")
SETTINGS_PATH = f"repos/{REPO}/contents/.claude/settings.json?ref=main"
CALLER_PATH = f"repos/{REPO}/contents/.github/workflows/keel-pr-check.yml?ref=main"
KEEL_PATH = f"repos/{REPO}/contents/.claude/keel.toml?ref=main"
KEEL_TOML = 'version = 1\n\n[project]\nowners = ["acme"]\n\n[paths]\nrules = [".claude/**", ".github/**"]\n'
RULES_ERROR = "FAIL pins: add .claude/settings.json and .github/workflows/keel-pr-check.yml to paths.rules first; the required check refuses a pull request that changes a rules path beside other files"

COMMIT_ENV = {
    "PATH": os.environ.get("PATH", os.defpath),
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_AUTHOR_NAME": "Test",
    "GIT_AUTHOR_EMAIL": "test@example.com",
    "GIT_COMMITTER_NAME": "Test",
    "GIT_COMMITTER_EMAIL": "test@example.com",
}


def status(base, head):
    """Return where head stands against base in the history above, as GitHub's compare API says."""
    head = MAIN[-1] if head == "main" else head
    if base == head:
        return "identical"
    if OFF in (base, head):
        other = head if base == OFF else base
        if other != V1:
            return "diverged"
        return "behind" if head == V1 else "ahead"
    return "ahead" if MAIN.index(head) > MAIN.index(base) else "behind"


def settings_text(pin):
    """Return a default branch settings.json pinning Keel at pin, beside a key of the project's own."""
    return project_files.pin_settings('{"permissions": {"allow": ["Bash(ls)"]}}', pin)


def caller_at(pin):
    """Return Keel's caller pinned at pin."""
    return TEMPLATE.replace("0" * 40, pin)


def keel_routes(settings=V1, caller=V1, release=("v0.2.0", V2), keel_toml=KEEL_TOML):
    """Return gh routes for acme/notes pinned at settings and caller, with Keel's newest release (tag, commit)."""
    tag, sha = release
    routes = {
        ("GET", f"repos/{REPO}"): ok(repo()),
        ("GET", SETTINGS_PATH): ok(contents(settings_text(settings))),
        ("GET", CALLER_PATH): ok(contents(caller_at(caller))),
        ("GET", KEEL_PATH): ok(contents(keel_toml)),
        ("GET", f"repos/{KEEL}/releases/latest"): ok({"tag_name": tag, "name": tag}),
        ("GET", f"repos/{KEEL}/git/ref/tags/{tag}"): ok({"ref": f"refs/tags/{tag}", "object": {"type": "commit", "sha": sha}}),
        ("GET", f"repos/{KEEL}/git/ref/tags/v0.1.0"): ok({"ref": "refs/tags/v0.1.0", "object": {"type": "commit", "sha": V1}}),
    }
    for one in TREES:
        routes[("GET", f"repos/{KEEL}/git/commits/{one}")] = ok({"sha": one, "tree": {"sha": TREES[one]}})
        routes[("GET", f"repos/{KEEL}/contents/skills/pr-check/keel-pr-check.yml?ref={one}")] = ok(contents(TEMPLATE))
        for other in [*TREES, "main"]:
            routes[("GET", f"repos/{KEEL}/compare/{one}...{other}?per_page=1")] = ok({"status": status(one, other)})
    return routes


def write_files(root, files):
    """Write files, {relative path: text}, under root."""
    for path, text in files.items():
        place = root / path
        place.parent.mkdir(parents=True, exist_ok=True)
        place.write_text(text, encoding="utf-8")


def committed_tree(files_root):
    """Return the tree git commits for every file under files_root, ignored ones included."""
    with tempfile.TemporaryDirectory() as tmp:
        mirror = Path(tmp) / "mirror"
        shutil.copytree(files_root, mirror)
        for command in (["init", "-q"], ["add", "-A", "-f"], ["commit", "-q", "-m", "x"]):
            subprocess.run(["git", *command], cwd=mirror, env=COMMIT_ENV, capture_output=True, check=True)
        return subprocess.run(["git", "rev-parse", "HEAD^{tree}"], cwd=mirror, env=COMMIT_ENV, capture_output=True, text=True, check=True).stdout.strip()


def snapshot(root):
    """Return every path under root with its modification time, to show nothing was written there."""
    return sorted((str(path), path.lstat().st_mtime_ns) for path in [root, *root.rglob("*")])


class PluginTreeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.root = self.tmp / "plugin"
        write_files(self.root, {
            ".claude-plugin/plugin.json": '{"name": "keel", "version": "0.2.0"}\n',
            "skills/upgrade/upgrade.py": "print('hi')\n",
            "docs/guide.md": "# Guide\n",
            ".gitignore": "ignored.txt\n",
            "ignored.txt": "tracked although ignored\n",
        })  # fmt: skip
        (self.root / "skills" / "upgrade" / "upgrade.py").chmod(0o755)
        self.expected = committed_tree(self.root)

    def test_the_hash_is_the_tree_git_commits_for_the_same_files(self):
        self.assertEqual(upgrade.plugin_tree(self.root), self.expected)

    def test_files_the_install_or_python_add_and_user_git_settings_change_nothing(self):
        write_files(self.root, {
            ".in_use": "1\n",
            ".orphaned_at": "2026\n",
            "__pycache__/x.cpython-314.pyc": "x",
            "skills/upgrade/__pycache__/upgrade.cpython-314.pyc": "x",
        })  # fmt: skip
        config = self.tmp / "config"
        write_files(config, {"git/ignore": "*.md\n", "git/config": "[core]\n\tautocrlf = true\n"})
        bogus = {"XDG_CONFIG_HOME": str(config), "HOME": str(config), "GIT_DIR": str(self.tmp / "nowhere"), "GIT_INDEX_FILE": str(self.tmp / "index")}
        before = snapshot(self.root)
        with mock.patch.dict(os.environ, bogus):
            self.assertEqual(upgrade.plugin_tree(self.root), self.expected)
        self.assertEqual(snapshot(self.root), before, "nothing is written into the plugin root")
        self.assertFalse((self.tmp / "nowhere").exists())

    def test_an_edited_file_gives_another_hash(self):
        (self.root / "docs" / "guide.md").write_text("# Guide, edited\n", encoding="utf-8")
        self.assertNotEqual(upgrade.plugin_tree(self.root), self.expected)


class GitMessageTest(unittest.TestCase):
    def test_a_failure_names_the_git_subcommand_not_a_leading_option(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(setup.Stop) as failed:
                setup.git(tmp, "-c", "core.autocrlf=false", f"--work-tree={tmp}", "-C", tmp, "status", step="installed", env=upgrade.isolated_env(GIT_DIR=str(Path(tmp) / "none")))
            self.assertTrue(str(failed.exception).startswith("FAIL installed: git status failed: "), failed.exception)
            with mock.patch.object(setup.subprocess, "run", side_effect=subprocess.TimeoutExpired("git", 300)), self.assertRaises(setup.Stop) as late:
                setup.git(tmp, "-c", "core.autocrlf=false", "write-tree", step="installed")
            self.assertEqual(str(late.exception), f"FAIL installed: git write-tree did not finish within {setup.TIMEOUT} s")


class UpgradeCase(SetupCase):
    """A checkout of acme/notes whose origin is served by the fake ssh, with the installed tree and claude stubbed."""

    def setUp(self):
        super().setUp()
        self.write_settings(V1)
        self.tree = TREES[V1]
        plugin = self.tmp / "plugin"
        write_files(plugin, {".claude-plugin/plugin.json": '{"name": "keel", "version": "0.1.0"}\n'})
        self.claude_calls, self.claude_answers = [], []
        self.plugins = self.tmp / "plugins"  # Claude Code's plugins root, never the real ~/.claude/plugins
        self.install_tree = None  # the tree of what claude plugin update installs
        patches = (
            mock.patch.object(upgrade, "PLUGIN_ROOT", plugin),
            mock.patch.object(upgrade, "plugin_tree", lambda root, step="installed": self.tree if root == plugin else self.install_tree),
            mock.patch.dict(os.environ, {"CLAUDE_CODE_PLUGIN_CACHE_DIR": str(self.plugins)}),
            mock.patch.object(upgrade, "KEEL_URL", str(self.tmp / "no-keel.git")),  # no test reaches GitHub
            mock.patch.object(upgrade, "claude_run", self.fake_claude),
        )
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)

    def fake_claude(self, args, cwd):
        """Record one claude call and give the next queued answer, a function of the call; with none queued, fail."""
        self.claude_calls.append((list(args), Path(cwd)))
        return self.claude_answers.pop(0)(args, cwd) if self.claude_answers else (1, "", "unexpected claude call\n")

    def run_upgrade(self, routes, *argv):
        """Run upgrade.main with gh answered from routes; return (exit code, stdout, the FakeGh)."""
        fake = FakeGh(routes, self.root)
        out = io.StringIO()
        with mock.patch.object(setup, "gh_run", fake), contextlib.redirect_stdout(out):
            code = upgrade.main([*argv, "--root", str(self.root)])
        return code, out.getvalue(), fake

    def asked(self, out):
        """Return (the last line of out without its approval code, the code); the line must be an ASK line that ends with one."""
        found = re.fullmatch(r"(ASK \w+: .*), approval code ([0-9a-f]{16})", out.splitlines()[-1])
        self.assertIsNotNone(found, out)
        return found.groups()

    def run_yes(self, routes):
        """Run upgrade on routes without --yes, then with --yes and the approval code that run showed; return what the second run gives."""
        code, out, _ = self.run_upgrade(routes)
        self.assertEqual(code, 1, out)
        return self.run_upgrade(routes, "--yes", self.asked(out)[1])

    def assert_only_reads(self, fake):
        """Assert that every gh call was a GET or a read-only gh command, and that claude never ran."""
        self.assertEqual(self.claude_calls, [])
        for key in fake.keys():
            self.assertIn(key[0], ("GET", "pr"), key)
            if key[0] == "pr":
                self.assertIn(key[1], ("list", "view"), key)

    def keel_calls(self, fake):
        """Return the gh api paths called under Keel's repository."""
        return [key[1] for key in fake.keys() if key[1].startswith(f"repos/{KEEL}")]


class ReadTest(UpgradeCase):
    def test_reports_the_installed_commit_the_release_and_the_pins(self):
        self.tree = TREES[V2]
        code, out, fake = self.run_upgrade(keel_routes(V2, V2))
        lines = out.splitlines()
        self.assertEqual(lines[:4], [
            "PASS repo: acme/notes, public",
            f"PASS installed: Keel {V2}",
            f"PASS release: v0.2.0 at {V2}, on Keel's main",
            f"PASS pins: settings at {V2}, caller at {V2}, equal; installed Keel {V2} equals both pins; newest release v0.2.0 at {V2} equals both pins",
        ], out)  # fmt: skip
        self.assert_only_reads(fake)

    def test_a_user_with_write_access_who_is_not_an_admin_passes_the_repo_step(self):
        self.tree = TREES[V2]
        routes = keel_routes(V2, V2)
        routes[("GET", f"repos/{REPO}")] = ok(repo(admin=False))
        code, out, fake = self.run_upgrade(routes)
        self.assertEqual((code, out.splitlines()[0]), (0, "PASS repo: acme/notes, public"), out)
        self.assert_only_reads(fake)

    def test_a_fork_is_refused_naming_upgrade(self):
        routes = keel_routes()
        routes[("GET", f"repos/{REPO}")] = ok(repo(fork=True))
        code, out, fake = self.run_upgrade(routes)
        self.assertEqual((code, out.splitlines()[-1]), (2, "FAIL repo: acme/notes is a fork; run /keel:upgrade in the repository it was forked from"))
        self.assert_only_reads(fake)

    def test_the_pins_line_says_which_pin_each_commit_equals(self):
        self.tree = TREES[V1]
        code, out, fake = self.run_upgrade(keel_routes(V1, V2))
        self.assertIn(f"PASS pins: settings at {V1}, caller at {V2}, not equal; installed Keel {V1} equals the settings pin only; newest release v0.2.0 at {V2} equals the caller pin only\n", out)
        self.tree = TREES[V3]
        code, out, fake = self.run_upgrade(keel_routes(V1, V1, ("v0.3.0", V3)))
        self.assertIn(f"installed Keel {V3} equals neither pin; newest release v0.3.0 at {V3} equals neither pin\n", out)

    def test_the_installed_commit_is_the_candidate_whose_tree_matches(self):
        cases = {
            "the release": (TREES[V2], V2, {}),
            "the tag of the installed version": (TREES[V1], V1, {}),
            "the settings pin": (TREES[V3], V3, {"settings": V3, "caller": V2, "release": ("v0.3.0", V2)}),
            "the caller pin": (TREES[V3], V3, {"settings": V2, "caller": V3, "release": ("v0.3.0", V2)}),
        }
        self.write_settings(V2)
        for name, (tree, expected, given) in cases.items():
            with self.subTest(name):
                self.tree = tree
                _, out, _ = self.run_upgrade(keel_routes(**{"settings": V2, "caller": V2, **given}))
                self.assertIn(f"PASS installed: Keel {expected}\n", out)

    def test_the_checkout_pin_is_a_candidate_too(self):
        self.write_settings(OFF)
        self.tree = TREES[OFF]
        routes = keel_routes(V2, V2)
        routes[("GET", f"repos/{KEEL}/git/ref/tags/v0.1.0")] = NOT_FOUND
        _, out, fake = self.run_upgrade(routes)
        self.assertIn(f"PASS installed: Keel {OFF}\n", out)

    def test_an_unknown_candidate_is_skipped(self):
        self.write_settings("9" * 40)
        self.tree = TREES[V2]
        routes = keel_routes(V2, V2)
        routes[("GET", f"repos/{KEEL}/git/commits/{'9' * 40}")] = NOT_FOUND
        _, out, _ = self.run_upgrade(routes)
        self.assertIn(f"PASS installed: Keel {V2}\n", out)

    def test_no_matching_tree_fails_and_changes_nothing(self):
        self.tree = "e" * 40
        code, out, fake = self.run_upgrade(keel_routes(V1, V1))
        self.assertEqual(code, 2)
        self.assertEqual(out.splitlines()[-1], "FAIL installed: cannot prove which Keel commit is installed")
        self.assert_only_reads(fake)

    def test_a_pin_that_is_not_a_full_hash_fails_before_any_keel_call(self):
        for settings, caller in (("main", V1), (V1[:39], V1), ("A" * 40, V1), (V1, "main"), (V1, V1[:39])):
            with self.subTest(settings=settings, caller=caller):
                code, out, fake = self.run_upgrade(keel_routes(settings, caller))
                self.assertEqual(code, 2)
                self.assertTrue(out.splitlines()[-1].startswith("FAIL pins: "), out)
                self.assertEqual(self.keel_calls(fake), [])

    def test_a_caller_that_calls_keel_twice_or_not_at_all_fails(self):
        for text in (caller_at(V1) + f"  again:\n    uses: quiet-node/keel/.github/workflows/pr-check.yml@{V1}\n", caller_at(V1).replace("quiet-node/keel", "someone/else")):
            with self.subTest(text=text):
                routes = keel_routes()
                routes[("GET", CALLER_PATH)] = ok(contents(text))
                code, out, fake = self.run_upgrade(routes)
                self.assertEqual(code, 2)
                self.assertTrue(out.splitlines()[-1].startswith("FAIL pins: "), out)
                self.assertEqual(self.keel_calls(fake), [])

    def test_a_settings_pin_of_another_repository_is_refused(self):
        sources = {
            "another repository": {"source": "github", "repo": "mallory/keel", "ref": V1},
            "a git url": {"source": "git", "url": "https://github.com/quiet-node/keel.git", "ref": V1},
            "an extra key": {"source": "github", "repo": "quiet-node/keel", "path": "fork", "ref": V1},
        }
        for name, source in sources.items():
            with self.subTest(name):
                routes = keel_routes()
                routes[("GET", SETTINGS_PATH)] = ok(contents(json.dumps({"extraKnownMarketplaces": {"keel": {"source": source}}})))
                code, out, fake = self.run_upgrade(routes)
                self.assertEqual((code, out.splitlines()[-1]), (2, "FAIL pins: .claude/settings.json on main does not pin Keel's repository quiet-node/keel; fix it by hand"), out)
                self.assertEqual(self.keel_calls(fake), [])

    def test_no_caller_fails_naming_setup(self):
        routes = keel_routes()
        routes[("GET", CALLER_PATH)] = NOT_FOUND
        code, out, _ = self.run_upgrade(routes)
        self.assertEqual((code, out.splitlines()[-1]), (2, "FAIL pins: no caller on main; run /keel:setup first"))

    def test_no_settings_pin_fails(self):
        routes = keel_routes()
        routes[("GET", SETTINGS_PATH)] = NOT_FOUND
        code, out, _ = self.run_upgrade(routes)
        self.assertEqual(code, 2)
        self.assertTrue(out.splitlines()[-1].startswith("FAIL pins: .claude/settings.json"), out)

    def test_a_release_tag_that_is_not_a_safe_name_never_reaches_a_url(self):
        for tag in ("../../x", "v1/../../repos", "v1?x=1", "", "-v1", "v1..2", "v1\n"):
            with self.subTest(tag=tag):
                routes = keel_routes()
                routes[("GET", f"repos/{KEEL}/releases/latest")] = ok({"tag_name": tag})
                code, out, fake = self.run_upgrade(routes)
                self.assertEqual(code, 2)
                self.assertTrue(out.splitlines()[-1].startswith("FAIL release: "), out)
                self.assertFalse([path for path in self.keel_calls(fake) if "/git/" in path], fake.keys())

    def test_an_annotated_tag_is_peeled_to_its_commit(self):
        self.tree = TREES[V2]
        routes = keel_routes(V2, V2)
        routes[("GET", f"repos/{KEEL}/git/ref/tags/v0.2.0")] = ok({"object": {"type": "tag", "sha": "5" * 40}})
        routes[("GET", f"repos/{KEEL}/git/tags/{'5' * 40}")] = ok({"object": {"type": "commit", "sha": V2}})
        _, out, _ = self.run_upgrade(routes)
        self.assertIn(f"PASS release: v0.2.0 at {V2}, on Keel's main\n", out)

    def test_a_tag_whose_commit_is_not_a_full_hash_fails(self):
        routes = keel_routes()
        routes[("GET", f"repos/{KEEL}/git/ref/tags/v0.2.0")] = ok({"object": {"type": "commit", "sha": "main"}})
        code, out, fake = self.run_upgrade(routes)
        self.assertEqual(code, 2)
        self.assertTrue(out.splitlines()[-1].startswith("FAIL release: "), out)

    def test_a_release_that_is_not_on_keel_main_fails(self):
        self.tree = TREES[OFF]
        code, out, fake = self.run_upgrade(keel_routes(V1, V1, ("v0.2.0", OFF)))
        self.assertEqual(code, 2)
        self.assertEqual(out.splitlines()[-1], f"FAIL release: v0.2.0 points at {OFF}, which is not on Keel's main")
        self.assert_only_reads(fake)



class DecideTest(UpgradeCase):
    def decide(self, settings, caller, release, installed, checkout=V1):
        """Run upgrade without --yes on pins settings and caller, the newest release (tag, commit), and installed."""
        self.write_settings(checkout)
        self.tree = TREES[installed]
        return self.run_upgrade(keel_routes(settings, caller, release))

    def test_each_state_gets_one_answer(self):
        cases = {
            "all equal": ((V2, V2, ("v0.2.0", V2), V2), 0, f"PASS upgrade: Keel {V2} installed and pinned, the newest release v0.2.0"),
            "pins ahead of the release": ((V3, V3, ("v0.2.0", V2), V3), 0, f"PASS upgrade: Keel {V3} installed and pinned, ahead of the newest release v0.2.0"),
            "pins ahead of the installed Keel": ((V2, V2, ("v0.2.0", V2), V1), 1, f"ASK sync: install Keel {V2} on this machine"),
            "unreleased pins ahead of the installed Keel": ((V3, V3, ("v0.2.0", V2), V1), 1, f"ASK sync: install Keel {V3} on this machine"),
            "release ahead of the pins": ((V1, V1, ("v0.2.0", V2), V2), 1, f"ASK upgrade: move Keel from {V1} to v0.2.0 ({V2})"),
            "release ahead of one pin, equal to the other": ((V1, V2, ("v0.2.0", V2), V2), 1, f"ASK upgrade: move Keel from {V1} and {V2} to v0.2.0 ({V2})"),
        }
        for name, (state, code, last) in cases.items():
            with self.subTest(name):
                got, out, fake = self.decide(*state)
                self.assertEqual((got, self.asked(out)[0] if code == 1 else out.splitlines()[-1]), (code, last), out)
                self.assert_only_reads(fake)

    def test_no_move_goes_back_or_off_main(self):
        cases = {
            "installed newer than the pins": ((V1, V1, ("v0.1.0", V1), V2, V2), f"FAIL sync: the installed Keel {V2} is newer than the pins {V1}; /keel:upgrade never moves a machine to an older commit"),
            "installed diverged from the pins": ((V2, V2, ("v0.2.0", V2), OFF, OFF), f"FAIL sync: the installed Keel {OFF} has diverged from the pins {V2}; /keel:upgrade never moves a machine to an older commit"),
            "pins diverged from the release": ((OFF, OFF, ("v0.2.0", V2), V2), f"FAIL pins: {OFF} and the newest release v0.2.0 at {V2} have diverged; move the pins by hand"),
            "release behind one pin, pins not equal": ((V3, V1, ("v0.2.0", V2), V2), f"FAIL pins: .claude/settings.json pins {V3} and .github/workflows/keel-pr-check.yml pins {V1}; make them equal by hand, then run /keel:upgrade again"),
            "pins off main": ((OFF, OFF, ("v0.1.0", V1), V1), f"FAIL sync: the pins {OFF} are not on Keel's main"),
        }
        for name, (state, last) in cases.items():
            with self.subTest(name):
                got, out, fake = self.decide(*state)
                self.assertEqual((got, out.splitlines()[-1]), (2, last), out)
                self.assert_only_reads(fake)



class PlanTest(UpgradeCase):
    """The upgrade pull request a run shows before the owner's yes, built by the installed Keel, which is the newest release."""

    def setUp(self):
        super().setUp()
        self.tree = TREES[V2]

    def future_format(self):
        """Patch keel_config to a format 2 that its migrations.json reaches from format 1 with TO_FORMAT_2."""
        schema_tmp, schema = future_schema()
        migrations_tmp, migrations = migrations_with(TO_FORMAT_2)
        for cleanup in (schema_tmp.cleanup, migrations_tmp.cleanup):
            self.addCleanup(cleanup)
        for patch in (
            mock.patch.object(upgrade.keel_config, "SCHEMA_PATH", schema),
            mock.patch.object(upgrade.keel_config, "FORMAT", 2),
            mock.patch.object(upgrade.keel_config, "MIGRATIONS_PATH", migrations),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def test_shows_each_changed_file_as_a_diff_then_asks(self):
        code, out, fake = self.run_upgrade(keel_routes(V1, V1))
        self.assertEqual(code, 1, out)
        self.assertEqual(self.asked(out)[0], f"ASK upgrade: move Keel from {V1} to v0.2.0 ({V2})")
        for line in (
            "DIFF upgrade: .claude/settings.json",
            "    --- a/.claude/settings.json",
            "    +++ b/.claude/settings.json",
            f'    -        "ref": "{V1}"',
            f'    +        "ref": "{V2}"',
            "DIFF upgrade: .github/workflows/keel-pr-check.yml",
            f"    -    uses: quiet-node/keel/.github/workflows/pr-check.yml@{V1}",
            f"    +    uses: quiet-node/keel/.github/workflows/pr-check.yml@{V2}",
        ):
            with self.subTest(line=line):
                self.assertIn(line + "\n", out)
        self.assertNotIn("Bash(ls)", "".join(line for line in out.splitlines(keepends=True) if line.startswith(("    -", "    +"))), "other keys are kept")
        self.assertNotIn(".claude/keel.toml", out)
        self.assert_only_reads(fake)

    def test_a_current_keel_toml_is_left_byte_for_byte(self):
        text = '# Keel settings.\nversion = 1\n\n[project]\nowners = ["acme"]  # one owner\n\n[pull_requests.size]\nlimit = 400\nproduct_paths = ["src/**"]\n\n[paths]\nrules = [".claude/**", ".github/**"]\n'
        code, out, _ = self.run_upgrade(keel_routes(V1, V1, keel_toml=text))
        self.assertEqual(code, 1, out)
        self.assertNotIn(".claude/keel.toml", out)

    def test_the_whole_caller_becomes_the_release_s_caller(self):
        old_template = TEMPLATE.replace("name: Keel pull request check", "name: Keel check")
        routes = keel_routes(V1, V1)
        routes[("GET", f"repos/{KEEL}/contents/skills/pr-check/keel-pr-check.yml?ref={V1}")] = ok(contents(old_template))
        routes[("GET", CALLER_PATH)] = ok(contents(old_template.replace("0" * 40, V1)))
        code, out, _ = self.run_upgrade(routes)
        self.assertEqual(code, 1, out)
        self.assertIn("    -name: Keel check\n    +name: Keel pull request check\n", out)

    def test_a_caller_edited_by_hand_is_refused(self):
        routes = keel_routes(V1, V1)
        routes[("GET", CALLER_PATH)] = ok(contents(caller_at(V1) + "# ours\n"))
        code, out, fake = self.run_upgrade(routes)
        self.assertEqual(code, 2)
        self.assertTrue(out.splitlines()[-1].startswith("FAIL pins: the caller was edited by hand; "), out)
        self.assertNotIn("DIFF", out)
        self.assert_only_reads(fake)

    def test_settings_and_caller_must_both_be_rules_paths_or_neither(self):
        cases = {
            "only settings is a rules path": ('version = 1\n\n[project]\nowners = ["acme"]\n\n[paths]\nrules = [".claude/**"]\n', 2),
            "neither is a rules path": ('version = 1\n\n[project]\nowners = ["acme"]\n', 1),
            "both are rules paths": (KEEL_TOML, 1),
        }
        for name, (text, code) in cases.items():
            with self.subTest(name):
                got, out, fake = self.run_upgrade(keel_routes(V1, V1, keel_toml=text))
                self.assertEqual(got, code, out)
                if code == 2:
                    self.assertEqual(out.splitlines()[-1], RULES_ERROR)
                    self.assertNotIn("DIFF", out)
                self.assert_only_reads(fake)

    def test_a_keel_toml_in_an_older_format_is_migrated_by_the_installed_keel(self):
        self.future_format()
        text = KEEL_TOML + '\n[labels]\nslice_plan = "needs-slices"\n'
        code, out, _ = self.run_upgrade(keel_routes(V1, V1, keel_toml=text))
        self.assertEqual(code, 1, out)
        self.assertIn("DIFF upgrade: .claude/keel.toml\n", out)
        self.assertIn("    -version = 1\n", out)
        self.assertIn("    +version = 2\n", out)
        self.assertIn('    +split = "needs-slices"\n', out)

    def test_a_migration_keeps_the_comments_and_nested_tables_of_keel_toml(self):
        self.future_format()
        text = '# Keel settings.\nversion = 1\n\n[project]\nowners = ["acme"]  # one owner\n\n[labels]\nslice_plan = "needs-slices"  # the label\n\n[pull_requests.size]\nlimit = 400\nproduct_paths = ["src/**"]\n\n[paths]\nrules = [".claude/**", ".github/**"]\n'
        code, out, _ = self.run_upgrade(keel_routes(V1, V1, keel_toml=text))
        self.assertEqual(code, 1, out)
        diff = out.split("DIFF upgrade: .claude/keel.toml\n", 1)[1].splitlines()
        changed = [line for line in diff if line.startswith(("    -", "    +")) and not line.startswith(("    ---", "    +++"))]
        self.assertEqual(changed, ["    -version = 1", "    +version = 2", '    -slice_plan = "needs-slices"  # the label', '    +split = "needs-slices"  # the label'], out)

    def test_a_migrated_keel_toml_needs_both_files_as_rules_paths(self):
        self.future_format()
        text = 'version = 1\n\n[project]\nowners = ["acme"]\n\n[labels]\nslice_plan = "needs-slices"\n'
        code, out, fake = self.run_upgrade(keel_routes(V1, V1, keel_toml=text))
        self.assertEqual((code, out.splitlines()[-1]), (2, RULES_ERROR), out)
        self.assert_only_reads(fake)

    def test_a_keel_toml_that_is_missing_or_not_toml_is_refused(self):
        for answer in (NOT_FOUND, ok(contents("version = "))):
            with self.subTest(answer=answer):
                routes = keel_routes(V1, V1)
                routes[("GET", KEEL_PATH)] = answer
                code, out, fake = self.run_upgrade(routes)
                self.assertEqual(code, 2, out)
                self.assertTrue(out.splitlines()[-1].startswith("FAIL upgrade: "), out)
                self.assert_only_reads(fake)



NEW_TEMPLATE = TEMPLATE.replace("name: Keel pull request check", "name: Keel check v3")
CURRENT_SCHEMA = (ROOT / "shared" / "keel.schema.json").read_text(encoding="utf-8")
CANNOT_APPLY = 'FAIL upgrade: v0.3.0 needs a keel.toml change this Keel cannot apply; install v0.3.0 by hand (README "Updating Keel"), type /reload-plugins, then run /keel:upgrade'
LABELLED = KEEL_TOML + '\n[labels]\nslice_plan = "needs-slices"\n'


def format_2_schema():
    """Return the text of a schema in format 2, where labels holds split in place of slice_plan."""
    tmp, path = future_schema()
    with tmp:
        return path.read_text(encoding="utf-8")


class FetchTest(UpgradeCase):
    """A run by an installed Keel older than the newest release: the release's caller, format, and migrations come from its fetched tree, as data."""

    def setUp(self):
        super().setUp()
        self.keel = self.tmp / "keel.git"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(self.keel)], check=True)
        self.work = self.tmp / "keel-work"
        subprocess.run(["git", "init", "-q", "-b", "main", str(self.work)], check=True)
        self.sentinel = self.tmp / "ran.txt"
        patch = mock.patch.object(upgrade, "KEEL_URL", str(self.keel))
        patch.start()
        self.addCleanup(patch.stop)

    def release(self, files=None, schema=CURRENT_SCHEMA, migrations=()):
        """Commit a Keel release, push it to the fake Keel, and return its hash.

        The release holds Keel's new caller, schema, migrations.json with migrations, and a
        keel_config.py that creates the sentinel when it runs; files, {path: text}, then replace
        any of them, a None text removing the file and a Path making it a link to that path.
        """
        given = {
            "shared/keel_config.py": f"open({str(self.sentinel)!r}, 'w').close()\n",
            "skills/pr-check/keel-pr-check.yml": NEW_TEMPLATE,
            "shared/keel.schema.json": schema,
            "shared/migrations.json": json.dumps({"migrations": list(migrations)}),
            **(files or {}),
        }
        for path, text in given.items():
            place = self.work / path
            place.unlink(missing_ok=True)
            if isinstance(text, Path):
                place.parent.mkdir(parents=True, exist_ok=True)
                place.symlink_to(text)
            elif text is not None:
                write_files(self.work, {path: text})
        for command in (["add", "-A"], ["commit", "-q", "--allow-empty", "-m", "release"], ["push", "-q", "-f", str(self.keel), "HEAD:refs/heads/main"]):
            subprocess.run(["git", *command], cwd=self.work, env={**COMMIT_ENV, "GIT_ALLOW_PROTOCOL": "file"}, capture_output=True, check=True)
        return subprocess.run(["git", "rev-parse", "HEAD"], cwd=self.work, capture_output=True, text=True, check=True).stdout.strip()

    def routes(self, sha, keel_toml=KEEL_TOML):
        """Return keel_routes with keel_toml and the newest release v0.3.0 at sha, on main and ahead of every pin."""
        routes = keel_routes(V1, V1, ("v0.3.0", sha), keel_toml=keel_toml)
        routes[("GET", f"repos/{KEEL}/git/commits/{sha}")] = ok({"sha": sha, "tree": {"sha": "e" * 40}})
        routes[("GET", f"repos/{KEEL}/compare/{sha}...main?per_page=1")] = ok({"status": "identical"})
        routes[("GET", f"repos/{KEEL}/compare/{V1}...{sha}?per_page=1")] = ok({"status": "ahead"})
        return routes

    def refused(self, routes, last):
        """Run upgrade on routes and assert it fails with last, shows no diff, reads only, and runs nothing of the release."""
        code, out, fake = self.run_upgrade(routes)
        self.assertEqual((code, out.splitlines()[-1]), (2, last), out)
        self.assertNotIn("DIFF", out)
        self.assert_only_reads(fake)
        self.assertFalse(self.sentinel.exists(), "no file of the release runs")

    def test_a_release_in_the_same_format_leaves_keel_toml_and_runs_nothing(self):
        sha = self.release(migrations=[{"from": 1, "to": 2, "operations": [{"op": "run", "table": ""}]}])
        code, out, fake = self.run_upgrade(self.routes(sha))
        self.assertEqual(code, 1, out)
        self.assertEqual(self.asked(out)[0], f"ASK upgrade: move Keel from {V1} to v0.3.0 ({sha})")
        for line in ("    +name: Keel check v3", f"    +    uses: quiet-node/keel/.github/workflows/pr-check.yml@{sha}"):
            with self.subTest(line=line):
                self.assertIn(line + "\n", out)
        self.assertNotIn(".claude/keel.toml", out, "migrations.json is not even read")
        self.assertFalse(self.sentinel.exists(), "no file of the release runs")
        self.assert_only_reads(fake)

    def test_a_release_in_a_newer_format_migrates_keel_toml_with_its_data_alone(self):
        sha = self.release(schema=format_2_schema(), migrations=[TO_FORMAT_2])
        code, out, fake = self.run_upgrade(self.routes(sha, LABELLED))
        self.assertEqual(code, 1, out)
        for line in ("DIFF upgrade: .claude/keel.toml", "    -version = 1", "    +version = 2", '    -slice_plan = "needs-slices"', '    +split = "needs-slices"', "    +name: Keel check v3"):
            with self.subTest(line=line):
                self.assertIn(line + "\n", out)
        self.assertFalse(self.sentinel.exists(), "no file of the release runs")
        self.assert_only_reads(fake)

    def test_migrations_this_keel_cannot_apply_are_refused(self):
        cases = {
            "no migrations.json": None,
            "an operation this Keel does not know": json.dumps({"migrations": [step({"op": "run_code", "table": ""})]}),
            "not JSON": "{",
            "too large": json.dumps({"migrations": [TO_FORMAT_2]}) + " " * keel_config.MIGRATIONS_CAP,
        }
        for name, text in cases.items():
            with self.subTest(name):
                sha = self.release({"shared/migrations.json": text}, schema=format_2_schema())
                self.refused(self.routes(sha, LABELLED), CANNOT_APPLY)

    def test_a_symbolic_link_in_the_release_is_never_followed(self):
        mine = self.tmp / "mine"
        write_files(mine, {"migrations.json": json.dumps({"migrations": [TO_FORMAT_2]}), "schema.json": format_2_schema(), "caller.yml": NEW_TEMPLATE})
        cases = {
            "migrations.json": ({"shared/migrations.json": mine / "migrations.json"}, CANNOT_APPLY),
            "the schema": ({"shared/keel.schema.json": mine / "schema.json"}, "FAIL upgrade: cannot read the keel.toml format of v0.3.0"),
            "the caller": ({"skills/pr-check/keel-pr-check.yml": mine / "caller.yml"}, "FAIL upgrade: cannot read the caller of v0.3.0"),
        }
        for name, (files, last) in cases.items():
            with self.subTest(name):
                sha = self.release({"shared/keel.schema.json": format_2_schema(), "shared/migrations.json": json.dumps({"migrations": [TO_FORMAT_2]}), **files})
                self.refused(self.routes(sha, LABELLED), last)

    def refuse_a_linked_folder(self, files, last):
        """Release with the folders of files links to valid files of this machine, and expect the run to end on last."""
        mine = self.tmp / "mine"
        write_files(mine, {"keel.schema.json": format_2_schema(), "migrations.json": json.dumps({"migrations": [TO_FORMAT_2]}), "keel-pr-check.yml": NEW_TEMPLATE})
        sha = self.release({**{path: None for path in files}, **{Path(path).parent.as_posix(): mine for path in files}}, schema=format_2_schema(), migrations=[TO_FORMAT_2])
        self.refused(self.routes(sha, LABELLED), last)

    def test_a_symbolic_link_to_the_shared_folder_is_never_followed(self):
        self.refuse_a_linked_folder(["shared/keel_config.py", "shared/keel.schema.json", "shared/migrations.json"], "FAIL upgrade: cannot read the keel.toml format of v0.3.0")

    def test_a_symbolic_link_to_the_pr_check_folder_is_never_followed(self):
        self.refuse_a_linked_folder(["skills/pr-check/keel-pr-check.yml"], "FAIL upgrade: cannot read the caller of v0.3.0")

    def test_a_caller_or_schema_over_the_size_cap_is_refused(self):
        cases = {
            "the caller": ({"skills/pr-check/keel-pr-check.yml": NEW_TEMPLATE + "#" * 2400}, format_2_schema(), "FAIL upgrade: cannot read the caller of v0.3.0"),
            "the schema": ({}, format_2_schema() + " " * 200, "FAIL upgrade: cannot read the keel.toml format of v0.3.0"),
        }
        for name, (files, schema, last) in cases.items():
            with self.subTest(name), mock.patch.object(upgrade, "FILE_CAP", 2400):
                sha = self.release(files, schema=schema, migrations=[TO_FORMAT_2])
                self.refused(self.routes(sha, LABELLED), last)

    def test_a_release_format_that_cannot_be_read_is_refused(self):
        cases = {"no schema": None, "not JSON": "{", "a const that is text": '{"properties": {"version": {"const": "2"}}}', "a const that is a bool": '{"properties": {"version": {"const": true}}}'}
        for name, schema in cases.items():
            with self.subTest(name):
                self.refused(self.routes(self.release({"shared/keel.schema.json": schema})), "FAIL upgrade: cannot read the keel.toml format of v0.3.0")

    def test_a_migration_whose_source_is_missing_is_refused(self):
        sha = self.release(schema=format_2_schema(), migrations=[TO_FORMAT_2])
        self.refused(self.routes(sha), "FAIL upgrade: cannot migrate .claude/keel.toml on main to v0.3.0: has no table [labels]; fix it by hand")

    def test_a_migration_that_loses_the_owners_or_misses_the_release_format_is_refused(self):
        lose_owners = [step({"op": "remove_key", "table": "project", "key": "owners"}, {"op": "rename_key", "table": "labels", "from": "slice_plan", "to": "split"})]
        swap_owners = [step({"op": "remove_key", "table": "project", "key": "owners"}, {"op": "add_default", "table": "project", "key": "owners", "value": ["mallory"]}, {"op": "rename_key", "table": "labels", "from": "slice_plan", "to": "split"})]
        cases = {
            "a step that removes project.owners": (lose_owners, LABELLED),
            "a step that swaps project.owners for another login": (swap_owners, LABELLED),
            "a file newer than the release": ([TO_FORMAT_2], LABELLED.replace("version = 1", "version = 3")),
            "a version that is not an integer": ([TO_FORMAT_2], LABELLED.replace("version = 1", 'version = "1"')),
        }
        for name, (migrations, keel_toml) in cases.items():
            with self.subTest(name):
                sha = self.release(schema=format_2_schema(), migrations=migrations)
                self.refused(self.routes(sha, keel_toml), "FAIL upgrade: the migration of v0.3.0 gave no valid keel.toml; check it by hand")

    def test_a_migration_the_release_s_schema_refuses_is_refused(self):
        sha = self.release(schema=format_2_schema(), migrations=[step()])
        self.refused(self.routes(sha, LABELLED), "FAIL upgrade: the migration of v0.3.0 gave no valid keel.toml; check it by hand")

    def test_a_release_schema_that_cannot_be_read_is_refused(self):
        bad_pattern, bad_ref = json.loads(format_2_schema()), json.loads(format_2_schema())
        bad_pattern["properties"]["project"]["properties"]["owners"] = {"type": "array", "items": {"type": "string", "pattern": "(", "description": "a login"}}
        bad_ref["properties"]["labels"] = {"$ref": "#/nowhere"}
        for name, schema in {"a pattern that is no regex": bad_pattern, "a $ref to nothing": bad_ref}.items():
            with self.subTest(name):
                sha = self.release(schema=json.dumps(schema), migrations=[TO_FORMAT_2])
                self.refused(self.routes(sha, LABELLED), "FAIL upgrade: cannot read the keel.toml format of v0.3.0")

    def test_a_hash_keel_does_not_hold_is_refused(self):
        self.release()
        code, out, fake = self.run_upgrade(self.routes("5" * 40))
        self.assertEqual(code, 2, out)
        self.assertTrue(out.splitlines()[-1].startswith("FAIL upgrade: git fetch failed"), out)
        self.assert_only_reads(fake)

    def test_a_fetched_commit_other_than_the_release_is_refused(self):
        sha = self.release()
        real = upgrade.git

        def lying(root, *args, **kwargs):
            return "6" * 40 + "\n" if args == ("rev-parse", "FETCH_HEAD") else real(root, *args, **kwargs)

        with mock.patch.object(upgrade, "git", lying):
            code, out, _ = self.run_upgrade(self.routes(sha))
        self.assertEqual((code, out.splitlines()[-1]), (2, f"FAIL upgrade: fetched {'6' * 40}, not the release {sha}"))

    def test_a_release_caller_without_one_zero_hash_is_refused(self):
        sha = self.release({"skills/pr-check/keel-pr-check.yml": NEW_TEMPLATE.replace("0" * 40, "main")})
        code, out, _ = self.run_upgrade(self.routes(sha))
        self.assertEqual((code, out.splitlines()[-1]), (2, f"FAIL upgrade: the caller of v0.3.0 must hold exactly one zero hash"), out)



ISSUE_URL = f"https://github.com/{REPO}/issues/7"
PULL_URL = f"https://github.com/{REPO}/pull/8"


class OpenTest(UpgradeCase):
    """The owner's yes: one chore ticket, one branch, one pull request, and nothing installed."""

    def setUp(self):
        super().setUp()
        self.tree = TREES[V2]
        self.origin = self.bare(REPO)
        write_files(self.root, {".claude/settings.json": settings_text(V1), ".github/workflows/keel-pr-check.yml": caller_at(V1), ".claude/keel.toml": KEEL_TOML})
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "chore: adopt Keel")
        self.git("push", "-q", "origin", "main")
        self.sent = {}

    def capture(self, name, answer):
        """Return a gh route that keeps the --title and --body-file text it is sent under name, then answers answer."""

        def route(args):
            body = Path(args[args.index("--body-file") + 1]).read_text(encoding="utf-8")
            self.sent[name] = (args[args.index("--title") + 1], body, args)
            return answer

        return route

    def routes(self, login="acme", open_pulls=(), release=("v0.2.0", V2)):
        """Return the routes of a yes run by login, with open_pulls open and Keel's newest release (tag, commit)."""
        routes = keel_routes(V1, V1, release)
        routes[("GET", "user")] = ok({"login": login})
        routes[("pr", "list")] = ok(list(open_pulls))
        routes[("issue", "create")] = self.capture("issue", (0, ISSUE_URL + "\n", ""))
        routes[("pr", "create")] = self.capture("pr", (0, PULL_URL + "\n", ""))
        return routes

    def origin_git(self, *args):
        return subprocess.run(["git", "--git-dir", str(self.origin), *args], capture_output=True, text=True, check=True).stdout

    def test_the_pull_request_changes_only_the_ref_of_a_one_line_settings_file(self):
        one_line = '{"permissions": {"allow": ["Bash(ls)"]}, "extraKnownMarketplaces": {"keel": {"source": {"source": "github", "repo": "quiet-node/keel", "ref": "%s"}}}, "enabledPlugins": {"keel@keel": true}}\n' % V1
        write_files(self.root, {".claude/settings.json": one_line})
        self.git("commit", "-q", "-am", "chore: write settings on one line")
        self.git("push", "-q", "origin", "main")
        routes = self.routes()
        routes[("GET", SETTINGS_PATH)] = ok(contents(one_line))
        code, out, fake = self.run_yes(routes)
        self.assertEqual(code, 1, out)
        self.assertEqual(self.origin_git("show", "refs/heads/chore/7-keel-upgrade:.claude/settings.json"), one_line.replace(V1, V2))

    def test_yes_opens_one_chore_ticket_and_one_pull_request(self):
        head = self.git("rev-parse", "HEAD")
        code, out, fake = self.run_yes(self.routes())
        self.assertEqual(code, 1, out)
        self.assertEqual(out.splitlines()[-3:], [
            f"DONE ticket: opened {ISSUE_URL}",
            f"DONE upgrade: opened {PULL_URL} from chore/7-keel-upgrade",
            f"TODO merge: {PULL_URL}, then run /keel:upgrade to install it",
        ])  # fmt: skip
        self.assertNotIn("DIFF", out)
        title, body, args = self.sent["issue"]
        self.assertEqual(title, "chore: move Keel to v0.2.0")
        self.assertEqual(check_layout.problems("ticket", body), [])
        self.assertEqual([args[i + 1] for i, arg in enumerate(args) if arg == "--label"], ["type: chore", "size: S"])
        self.assertEqual(args[args.index("--repo") + 1], REPO)
        title, body, args = self.sent["pr"]
        self.assertEqual(title, "chore: move Keel to v0.2.0")
        self.assertEqual(check_commit_title.check_title(title, [], False), [])
        self.assertEqual(ticket_sections.ticket_refs(body), [(None, 7)])
        self.assertEqual(check_layout.problems("pr", body), [])
        for needle in (V1, V2, "v0.2.0", "rules change"):
            self.assertIn(needle, body)
        self.assertEqual((args[args.index("--base") + 1], args[args.index("--head") + 1]), ("main", "chore/7-keel-upgrade"))
        keys = fake.keys()
        self.assertEqual([args[2] for key, args, _ in fake.calls if key == ("label", "create")], ["type: chore", "size: S"])
        self.assertLess(keys.index(("label", "create")), keys.index(("issue", "create")))
        self.assertLess(keys.index(("issue", "create")), keys.index(("pr", "create")))
        branch = "refs/heads/chore/7-keel-upgrade"
        self.assertEqual(self.origin_git("rev-parse", f"{branch}^").strip(), self.origin_git("rev-parse", "main").strip())
        self.assertEqual(self.origin_git("diff", "--name-only", "main", branch).split(), [".claude/settings.json", ".github/workflows/keel-pr-check.yml"])
        self.assertEqual(self.origin_git("show", f"{branch}:.claude/settings.json"), project_files.pin_settings(settings_text(V1), V2))
        self.assertEqual(self.origin_git("show", f"{branch}:.github/workflows/keel-pr-check.yml"), caller_at(V2))
        self.assertEqual(self.origin_git("log", "-1", "--format=%s", branch).strip(), "chore: move Keel to v0.2.0")
        self.assertIn("Signed-off-by: Test <test@example.com>", self.origin_git("log", "-1", "--format=%B", branch))
        self.assertEqual((self.git("rev-parse", "HEAD"), self.git("status", "--porcelain")), (head, ""), "the checkout is unchanged")

    def test_a_pull_request_that_cannot_open_closes_the_new_ticket(self):
        routes = self.routes()
        routes[("pr", "create")] = (1, "", "boom\n")
        routes[("issue", "close")] = (0, "", "")
        code, out, fake = self.run_yes(routes)
        self.assertEqual(code, 2, out)
        self.assertIn("boom", out.splitlines()[-1])
        self.assertTrue(out.splitlines()[-1].endswith(f"; closed {ISSUE_URL} as not planned; delete the branch chore/7-keel-upgrade on origin"), out)
        (args,) = [args for key, args, _ in fake.calls if key == ("issue", "close")]
        self.assertEqual(args[:4], ["issue", "close", "7", "--repo"])
        self.assertEqual(args[4], REPO)
        self.assertEqual(args[args.index("--reason") + 1], "not planned")
        self.assertEqual(args[args.index("--comment") + 1], "/keel:upgrade could not open the pull request")

    def test_a_push_that_fails_closes_the_new_ticket(self):
        routes = self.routes()
        routes[("issue", "close")] = (0, "", "")
        # A setting and not a hook: the sandbox of review.py run-tests runs no program that a test writes.
        subprocess.run(["git", "config", "receive.hideRefs", "refs/heads"], cwd=self.origin, check=True)
        code, out, fake = self.run_yes(routes)
        self.assertEqual(code, 2, out)
        self.assertIn(("issue", "close"), fake.keys())
        self.assertNotIn(("pr", "create"), fake.keys())
        self.assertTrue(out.splitlines()[-1].endswith(f"; closed {ISSUE_URL} as not planned"), out)

    def test_a_branch_that_exists_is_refused_naming_upgrade(self):
        self.git("push", "-q", "origin", "HEAD:refs/heads/chore/7-keel-upgrade")
        routes = self.routes()
        routes[("issue", "close")] = (0, "", "")
        code, out, fake = self.run_yes(routes)
        self.assertEqual((code, out.splitlines()[-1]), (2, f"FAIL upgrade: branch chore/7-keel-upgrade exists with no open pull request; delete it or open its pull request, then run /keel:upgrade again; closed {ISSUE_URL} as not planned; delete the branch chore/7-keel-upgrade on origin"))
        self.assertIn(("issue", "close"), fake.keys())

    def test_the_ticket_names_one_file_in_the_singular(self):
        one = upgrade.ticket_body("v0.2.0", V2, f"`{V1}`", {".claude/settings.json": "{}"})
        self.assertIn("changes `.claude/settings.json` as `/keel:upgrade` showed it, and nothing else", one)
        two = upgrade.ticket_body("v0.2.0", V2, f"`{V1}`", {".claude/settings.json": "{}", ".claude/keel.toml": ""})
        self.assertIn("as `/keel:upgrade` showed them, and nothing else", two)
        self.assertEqual(check_layout.problems("ticket", one), [])

    def test_the_ticket_keeps_a_type_section_for_an_older_pinned_check(self):
        body = upgrade.ticket_body("v0.2.0", V2, f"`{V1}`", {".claude/settings.json": "{}"})
        self.assertEqual(ticket_sections.parse_type(ticket_sections.parse(body)["type"]), "chore")

    def test_a_ticket_that_cannot_be_closed_is_named_for_the_owner(self):
        routes = self.routes()
        routes[("pr", "create")] = (1, "", "boom\n")
        routes[("issue", "close")] = (1, "", "denied\n")
        code, out, _ = self.run_yes(routes)
        last = out.splitlines()[-1]
        self.assertEqual(code, 2, out)
        self.assertIn("boom", last)
        self.assertTrue(last.endswith(f"; close {ISSUE_URL} by hand; delete the branch chore/7-keel-upgrade on origin"), last)

    def test_a_file_with_crlf_line_ends_is_read_as_the_same_file(self):
        crlf = KEEL_TOML.replace("\n", "\r\n")
        (self.root / ".claude" / "keel.toml").write_bytes(crlf.encode("utf-8"))
        self.git("commit", "-q", "-am", "chore: write keel.toml with CRLF")
        self.git("push", "-q", "origin", "main")
        routes = self.routes()
        routes[("GET", KEEL_PATH)] = ok(contents(crlf))
        code, out, _ = self.run_yes(routes)
        self.assertEqual(code, 1, out)
        self.assertIn(f"DONE ticket: opened {ISSUE_URL}\n", out)

    def test_a_signed_in_user_who_is_not_an_owner_is_refused(self):
        code, out, fake = self.run_yes(self.routes(login="mallory"))
        self.assertEqual((code, out.splitlines()[-1]), (2, "FAIL upgrade: mallory is not in project.owners of .claude/keel.toml, so the ticket would not count"))
        self.assert_only_reads(fake)
        code, out, _ = self.run_yes(self.routes(login="ACME"))
        self.assertEqual(code, 1, out)
        self.assertIn("DONE ticket", out, "logins compare ignoring case, as GitHub's do")

    def open_upgrades(self, routes, *pulls):
        """Add open upgrade pull requests of this repository to routes, each (url, base branch, [(path, changeType)], {path: text at its head})."""
        heads = {url: str(index + 5) * 40 for index, (url, *_) in enumerate(pulls)}
        views = {url: {"baseRefName": base, "headRefOid": heads[url], "files": [{"path": path, "changeType": change} for path, change in changes]} for url, base, changes, _ in pulls}
        routes[("pr", "list")] = ok([{"url": url, "headRefName": "chore/7-keel-upgrade", "isCrossRepository": False} for url, *_ in pulls])
        routes[("pr", "view")] = lambda args: ok(views[args[2]])
        for url, _, _, texts in pulls:
            for path, text in texts.items():
                routes[("GET", f"repos/{REPO}/contents/{path}?ref={heads[url]}")] = ok(contents(text))
        return routes

    def upgrade_pull(self, url=PULL_URL, base="main", changes=None, **texts):
        """Return an open upgrade pull request for open_upgrades: by default the one this release opens, with texts replacing the files at its head."""
        files = {".claude/settings.json": project_files.pin_settings(settings_text(V1), V2), ".github/workflows/keel-pr-check.yml": caller_at(V2), **texts}
        return (url, base, changes or [(path, "MODIFIED") for path in files], files)

    def test_an_open_upgrade_pull_request_of_this_release_stops_the_run(self):
        code, out, fake = self.run_yes(self.open_upgrades(self.routes(), self.upgrade_pull()))
        self.assertEqual((code, out.splitlines()[-1]), (1, f"TODO merge: {PULL_URL}, then run /keel:upgrade to install it"))
        self.assert_only_reads(fake)
        others = [{"url": "x", "headRefName": "chore/7-keel-upgrade", "isCrossRepository": True}, {"url": "y", "headRefName": "chore/keel-upgrade", "isCrossRepository": False}]
        code, out, fake = self.run_yes(self.routes(open_pulls=others))
        self.assertIn(("issue", "create"), fake.keys(), "a fork's or another branch's pull request does not count")

    def test_an_open_upgrade_pull_request_that_is_not_this_release_s_is_refused(self):
        settings, caller = ".claude/settings.json", ".github/workflows/keel-pr-check.yml"
        cases = {
            "another base": [self.upgrade_pull(base="develop")],
            "another pin": [self.upgrade_pull(**{settings: project_files.pin_settings(settings_text(V1), V3)})],
            "another caller": [self.upgrade_pull(**{caller: caller_at(V2) + "# ours\n"})],
            "one more file": [self.upgrade_pull(changes=[(settings, "MODIFIED"), (caller, "MODIFIED"), ("src/app.py", "MODIFIED")])],
            "a file renamed onto a pin": [self.upgrade_pull(changes=[(settings, "RENAMED"), (caller, "MODIFIED")])],
            "a file it leaves out": [self.upgrade_pull(changes=[(settings, "MODIFIED")])],
            "a second pull request beside the right one": [self.upgrade_pull(), self.upgrade_pull(url=f"https://github.com/{REPO}/pull/9", base="develop")],
        }
        for name, pulls in cases.items():
            with self.subTest(name):
                code, out, fake = self.run_yes(self.open_upgrades(self.routes(), *pulls))
                wrong = pulls[-1][0]
                self.assertEqual((code, out.splitlines()[-1]), (2, f"FAIL upgrade: {wrong} is an open upgrade pull request that does not match v0.2.0; check it by hand"), out)
                self.assert_only_reads(fake)

    def test_yes_acts_only_on_the_tag_release_and_files_it_showed(self):
        _, out, _ = self.run_upgrade(self.routes())
        shown = self.asked(out)[1]
        newer = self.routes(release=("v0.3.0", V3))
        renamed = self.routes(release=("v0.2.1", V2))
        edited = self.routes()
        edited[("GET", SETTINGS_PATH)] = ok(contents(project_files.pin_settings('{"permissions": {"allow": ["Bash(pwd)"]}}', V1)))
        for name, routes, tree in (("a newer release", newer, TREES[V3]), ("another tag", renamed, TREES[V2]), ("another file", edited, TREES[V2])):
            with self.subTest(name):
                self.tree = tree
                code, out, fake = self.run_upgrade(routes, "--yes", shown)
                self.assertEqual((code, out.splitlines()[-1]), (2, "FAIL upgrade: what /keel:upgrade would open changed since you said yes; run /keel:upgrade again"), out)
                self.assertNotIn("DIFF", out)
                self.assertNotIn(("GET", "user"), fake.keys())
                self.assert_only_reads(fake)

    def test_a_default_branch_that_changed_since_it_was_read_is_refused(self):
        write_files(self.root, {".claude/keel.toml": KEEL_TOML + "\n[commits]\nscopes = []\n"})
        self.git("commit", "-q", "-am", "chore: change keel.toml")
        self.git("push", "-q", "origin", "main")
        code, out, fake = self.run_yes(self.routes())
        self.assertEqual((code, out.splitlines()[-1]), (2, "FAIL upgrade: main changed while /keel:upgrade read it; run /keel:upgrade again"))
        self.assert_only_reads(fake)



class SyncTest(UpgradeCase):
    """Pins merged ahead of this machine's Keel: install exactly the pinned commit, and leave the checkout as it was."""

    def setUp(self):
        super().setUp()
        self.tree = TREES[V1]
        write_files(self.root, {".claude/settings.json": settings_text(V2)})
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "chore: move Keel to v0.2.0")
        self.head = (self.root / ".claude" / "settings.json").read_bytes()
        self.install_tree = TREES[V2]
        self.record_install()

    def record_install(self, **given):
        """Write the plugins root's installed_plugins.json with keel@keel installed for this checkout, its entry's fields replaced by given."""
        install = self.plugins / "cache" / "keel" / "keel" / "0.2.0"
        install.mkdir(parents=True, exist_ok=True)
        entries = [
            {"scope": "project", "projectPath": str(self.tmp / "elsewhere"), "installPath": str(self.tmp / "elsewhere-install"), "version": "0.1.0"},
            {"scope": "project", "projectPath": str(self.root), "installPath": str(install), "version": "0.2.0", **given},
        ]
        write_files(self.plugins, {"installed_plugins.json": json.dumps({"version": 2, "plugins": {"keel@keel": entries}})})

    def rewrite(self, change):
        """Return a claude answer that rewrites the checkout's settings.json with change(settings), as marketplace add does."""

        def answer(args, cwd):
            path = Path(cwd) / ".claude" / "settings.json"
            path.write_text(json.dumps(change(json.loads(path.read_text(encoding="utf-8"))), indent=4), encoding="utf-8")
            return (0, "Successfully added marketplace: keel\n", "")

        return answer

    def test_yes_installs_the_pinned_commit_and_leaves_the_checkout_unchanged(self):
        self.claude_answers = [self.rewrite(lambda settings: dict(reversed(settings.items()))), lambda args, cwd: (0, "updated\n", "")]
        code, out, fake = self.run_yes(keel_routes(V2, V2))
        self.assertEqual(code, 1, out)
        self.assertEqual(out.splitlines()[-3:], [f"DONE marketplace: Keel's marketplace on this machine is at {V2}", f"DONE sync: installed Keel {V2} on this machine", "TODO reload: type /reload-plugins"])
        self.assertEqual(self.claude_calls, [
            (["plugin", "marketplace", "add", f"quiet-node/keel#{V2}", "--scope", "project"], self.root),
            (["plugin", "update", "keel@keel", "--scope", "project"], self.root),
        ])  # fmt: skip
        self.assertEqual((self.root / ".claude" / "settings.json").read_bytes(), self.head)
        self.assertEqual(self.git("status", "--porcelain"), "")
        self.assertFalse([key for key in fake.keys() if key[0] != "GET"])

    def test_a_sync_whose_install_is_not_the_pin_fails(self):
        cases = {
            "files of another commit": ({}, TREES[V1]),
            "no entry for this checkout": ({"projectPath": str(self.tmp / "other")}, TREES[V2]),
            "an entry of user scope": ({"scope": "user"}, TREES[V2]),
            "an install folder that is gone": ({"installPath": str(self.tmp / "gone")}, TREES[V2]),
        }
        for name, (given, tree) in cases.items():
            with self.subTest(name):
                self.record_install(**given)
                self.install_tree = tree
                self.claude_calls, self.claude_answers = [], [self.rewrite(lambda settings: {**settings, "theirs": True}), lambda args, cwd: (0, "", "")]
                code, out, _ = self.run_yes(keel_routes(V2, V2))
                self.assertEqual((code, out.splitlines()[-1]), (2, f"FAIL sync: the installed Keel is not {V2}; Keel's marketplace is already at {V2}; run /keel:upgrade again"), out)
                self.assertNotIn("DONE sync", out)
                self.assertEqual((self.root / ".claude" / "settings.json").read_bytes(), self.head)
        (self.plugins / "installed_plugins.json").unlink()
        self.claude_calls, self.claude_answers = [], [lambda args, cwd: (0, "", ""), lambda args, cwd: (0, "", "")]
        code, out, _ = self.run_yes(keel_routes(V2, V2))
        self.assertEqual((code, out.splitlines()[-1]), (2, f"FAIL sync: the installed Keel is not {V2}; Keel's marketplace is already at {V2}; run /keel:upgrade again"), out)

    def test_a_fail_after_the_marketplace_moved_says_so(self):
        rewrite = self.rewrite(lambda settings: {**settings, "theirs": True})
        moved = f"DONE marketplace: Keel's marketplace on this machine is at {V2}"
        self.claude_answers = [rewrite, lambda args, cwd: (1, "", "boom\n")]
        code, out, _ = self.run_yes(keel_routes(V2, V2))
        self.assertEqual((code, out.splitlines()[-2:]), (2, [moved, f"FAIL sync: claude plugin update keel@keel failed: boom; Keel's marketplace is already at {V2}; run /keel:upgrade again"]), out)
        real = upgrade.git

        def no_restore(root, *args, **kwargs):
            """Run git, except that restore fails."""
            if args[0] == "restore":
                raise setup.Stop("FAIL sync: git restore failed: locked")
            return real(root, *args, **kwargs)

        self.claude_calls, self.claude_answers = [], [rewrite, lambda args, cwd: (0, "", "")]
        with mock.patch.object(upgrade, "git", no_restore):
            code, out, _ = self.run_yes(keel_routes(V2, V2))
        self.assertEqual((code, out.splitlines()[-1]), (2, f"FAIL sync: git restore failed: locked; restore .claude/settings.json by hand; Keel's marketplace is already at {V2}; run /keel:upgrade again"), out)

    def test_the_plugins_root_is_claude_code_s(self):
        self.assertEqual(upgrade.plugins_root(), self.plugins)
        with mock.patch.dict(os.environ, {"HOME": str(self.tmp)}):
            os.environ.pop("CLAUDE_CODE_PLUGIN_CACHE_DIR")
            self.assertEqual(upgrade.plugins_root(), self.tmp / ".claude" / "plugins")

    def test_a_settings_json_with_crlf_line_ends_gets_head_s_bytes_back(self):
        (self.root / ".claude" / "settings.json").write_bytes(settings_text(V2).replace("\n", "\r\n").encode("utf-8"))
        self.git("commit", "-q", "-am", "chore: write settings.json with CRLF")
        head = (self.root / ".claude" / "settings.json").read_bytes()
        self.claude_answers = [self.rewrite(lambda settings: dict(reversed(settings.items()))), lambda args, cwd: (0, "", "")]
        code, out, _ = self.run_yes(keel_routes(V2, V2))
        self.assertEqual(code, 1, out)
        self.assertEqual((self.root / ".claude" / "settings.json").read_bytes(), head)
        self.assertEqual(self.git("status", "--porcelain"), "")

    def test_every_exit_leaves_a_checkout_that_held_head_s_bytes_as_it_was(self):
        rewrite = self.rewrite(lambda settings: {**settings, "theirs": True})

        def rewrite_and_fail(args, cwd):
            """Rewrite settings.json as marketplace add does, then fail."""
            rewrite(args, cwd)
            return (1, "", "boom\n")

        def raises(error):
            """Return a claude answer that raises error, as running claude can."""

            def answer(args, cwd):
                raise error

            return answer

        cases = {
            "add rewrites the file, then fails": ([rewrite_and_fail], 2),
            "update fails": ([rewrite, lambda args, cwd: (1, "", "boom\n")], 2),
            "update times out": ([rewrite, raises(subprocess.TimeoutExpired("claude", 300))], 2),
            "update cannot run": ([rewrite, raises(FileNotFoundError(2, "No such file or directory"))], 2),
            "both pass": ([rewrite, lambda args, cwd: (0, "", "")], 1),
        }
        for name, (answers, expected) in cases.items():
            with self.subTest(name):
                self.claude_calls, self.claude_answers = [], answers
                code, out, _ = self.run_yes(keel_routes(V2, V2))
                self.assertEqual(code, expected, out)
                self.assertEqual((self.root / ".claude" / "settings.json").read_bytes(), self.head)
                self.assertEqual(self.git("status", "--porcelain"), "")

    def test_an_exit_no_fail_line_names_still_leaves_the_checkout_as_it_was(self):
        rewrite = self.rewrite(lambda settings: {**settings, "theirs": True})

        def rewrite_and_stop(args, cwd):
            """Rewrite settings.json as marketplace add does, then stop as an interrupt does."""
            rewrite(args, cwd)
            raise RuntimeError("interrupted")

        self.claude_answers = [rewrite_and_stop]
        with self.assertRaises(RuntimeError):
            self.run_yes(keel_routes(V2, V2))
        self.assertEqual((self.root / ".claude" / "settings.json").read_bytes(), self.head)
        self.assertEqual(self.git("status", "--porcelain"), "")

    def test_a_restore_that_fails_after_claude_failed_keeps_claude_s_fail_line(self):
        rewrite = self.rewrite(lambda settings: {**settings, "theirs": True})

        def rewrite_and_fail(args, cwd):
            """Rewrite settings.json as marketplace add does, then fail."""
            rewrite(args, cwd)
            return (1, "", "boom\n")

        real = upgrade.git

        def no_restore(root, *args, **kwargs):
            """Run git, except that restore fails."""
            if args[0] == "restore":
                raise setup.Stop("FAIL sync: git restore failed: locked")
            return real(root, *args, **kwargs)

        self.claude_answers = [rewrite_and_fail]
        with mock.patch.object(upgrade, "git", no_restore):
            code, out, _ = self.run_yes(keel_routes(V2, V2))
        self.assertEqual((code, out.splitlines()[-1]), (2, "FAIL sync: claude plugin marketplace add failed: boom; restore .claude/settings.json by hand"))

    def test_a_local_edit_stays_with_what_claude_wrote_beside_it(self):
        write_files(self.root, {".claude/settings.json": project_files.pin_settings('{"permissions": {"allow": ["Bash(ls)"]}, "mine": true}', V2)})
        self.claude_answers = [self.rewrite(lambda settings: {**settings, "theirs": True}), lambda args, cwd: (0, "", "")]
        code, out, _ = self.run_yes(keel_routes(V2, V2))
        self.assertEqual(code, 1, out)
        self.assertEqual({key: value for key, value in json.loads((self.root / ".claude" / "settings.json").read_text(encoding="utf-8")).items() if key in ("mine", "theirs")}, {"mine": True, "theirs": True})

    def test_a_failing_or_missing_claude_stops_the_sync(self):
        self.claude_answers = [lambda args, cwd: (1, "", "Error: no such marketplace\x1b[0m\n")]
        code, out, _ = self.run_yes(keel_routes(V2, V2))
        self.assertEqual((code, out.splitlines()[-1]), (2, "FAIL sync: claude plugin marketplace add failed: Error: no such marketplace?[0m"))
        self.assertEqual(len(self.claude_calls), 1, "update never runs after a failed add")

        def missing(args, cwd):
            raise FileNotFoundError(2, "No such file or directory")

        self.claude_calls, self.claude_answers = [], [missing]
        code, out, _ = self.run_yes(keel_routes(V2, V2))
        self.assertEqual((code, out.splitlines()[-1]), (2, "FAIL sync: cannot run claude: No such file or directory"))

    def test_yes_installs_only_the_pin_it_showed(self):
        _, out, _ = self.run_upgrade(keel_routes(V2, V2))
        code, out, fake = self.run_upgrade(keel_routes(V3, V3, ("v0.3.0", V3)), "--yes", self.asked(out)[1])
        self.assertEqual((code, out.splitlines()[-1]), (2, "FAIL sync: what /keel:upgrade would install changed since you said yes; run /keel:upgrade again"), out)
        self.assert_only_reads(fake)

    def test_without_yes_it_only_asks(self):
        code, out, fake = self.run_upgrade(keel_routes(V2, V2))
        self.assertEqual((code, self.asked(out)[0]), (1, f"ASK sync: install Keel {V2} on this machine"))
        self.assert_only_reads(fake)



class SkillTest(unittest.TestCase):
    def test_skill_runs_the_script_and_asks_once_before_each_yes(self):
        text = (ROOT / "skills" / "upgrade" / "SKILL.md").read_text(encoding="utf-8")
        match = re.match(r"---\n(.*?)\n---\n", text, re.S)
        keys = dict(line.split(": ", 1) for line in match.group(1).splitlines())
        self.assertEqual(keys["name"], "upgrade")
        self.assertNotIn(": ", keys["description"])
        for needle in ("upgrade.py", "--yes <code>", "approval code", "ASK upgrade", "ASK sync", "DIFF", "TODO", "/reload-plugins", "every line", "Never"):
            with self.subTest(needle=needle):
                self.assertIn(needle, text)
        self.assertLess(text.index("ASK upgrade"), text.index("--yes"))
        self.assertNotRegex(text, "[\u2013\u2014]")
        self.assertIn("migrations.json", keys["description"])
        self.assertIn("No code of a newer release runs", text)
        self.assertNotIn("own code", keys["description"])
        self.assertNotIn("Any `FAIL` changes nothing", text)
        self.assertIn("A `FAIL` before the first `DONE` line changes nothing", text)
        self.assertIn("names what is left", text)

    def test_the_script_runs_by_its_path_from_any_folder(self):
        with tempfile.TemporaryDirectory() as cwd:
            done = subprocess.run(
                [sys.executable, str(ROOT / "skills" / "upgrade" / "upgrade.py"), "--help"],
                cwd=cwd, env={"PATH": os.environ.get("PATH", os.defpath)}, capture_output=True, text=True, timeout=30, check=False,
            )  # fmt: skip
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("--yes", done.stdout)

    def test_every_public_function_has_a_docstring(self):
        import inspect

        for name, function in inspect.getmembers(upgrade, inspect.isfunction):
            if function.__module__ == "upgrade":
                with self.subTest(function=name):
                    self.assertTrue(inspect.getdoc(function))
        self.assertIn("--yes", upgrade.__doc__)
        self.assertNotRegex(Path(upgrade.__file__).read_text(encoding="utf-8"), "[\u2013\u2014]")


class RepinSettingsTest(unittest.TestCase):
    ONE_LINE = (
        '{"permissions": {"allow": ["Bash(ls)", "Bash(pwd)"]}, "note": {"ref": "%s"}, "extraKnownMarketplaces": '
        '{"keel": {"source": {"source": "github", "repo": "quiet-node/keel", "ref": "%s"}}}, "enabledPlugins": {"keel@keel": true}}\n'
    )

    def test_only_the_ref_value_changes_in_one_line_text(self):
        text = self.ONE_LINE % (V3, V1)
        self.assertEqual(project_files.repin_settings(text, V2), text.replace(f'"ref": "{V1}"', f'"ref": "{V2}"'))

    def test_a_decoy_ref_elsewhere_stays_untouched(self):
        edited = project_files.repin_settings(self.ONE_LINE % (V3, V1), V2)
        self.assertEqual(json.loads(edited)["note"], {"ref": V3})

    def test_refuses_when_keel_is_not_enabled(self):
        for text in (self.ONE_LINE % (V3, V1)).replace('"keel@keel": true', '"keel@keel": false'), '{"extraKnownMarketplaces": {"keel": {"source": {"source": "github", "repo": "quiet-node/keel", "ref": "%s"}}}}' % V1:
            with self.assertRaises(ValueError):
                project_files.repin_settings(text, V2)

    def test_refuses_when_enabled_plugins_is_not_an_object(self):
        for value in ('["keel@keel"]', '"keel@keel"', "null", "1"):
            with self.subTest(value), self.assertRaises(ValueError):
                project_files.repin_settings((self.ONE_LINE % (V3, V1)).replace('{"keel@keel": true}', value), V2)

    def test_refuses_when_the_pin_is_missing_or_malformed(self):
        enabled = '"enabledPlugins": {"keel@keel": true}'
        for text in ("{%s}", '{"extraKnownMarketplaces": [], %s}', '{"extraKnownMarketplaces": {"keel": {"source": {}}}, %s}', '{"extraKnownMarketplaces": {"keel": {"source": {"ref": 1}}}, %s}'):
            with self.subTest(text), self.assertRaises(ValueError):
                project_files.repin_settings(text % enabled, V2)

    def test_refuses_instead_of_guessing(self):
        for name, text in {"decoy holds the same hash": self.ONE_LINE % (V1, V1), "escaped hash": (self.ONE_LINE % (V3, V1)).replace(V1, "\\u0031" + V1[1:])}.items():
            with self.subTest(name), self.assertRaises(ValueError):
                project_files.repin_settings(text, V2)


if __name__ == "__main__":
    unittest.main()
