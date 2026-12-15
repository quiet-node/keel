"""Tests for scripts/pin.py, run as a user would run it."""

import ast
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PIN = ROOT / "scripts" / "pin.py"
HASH_A = "a" * 40
HASH_B = "b" * 40
WORKFLOWS = ".github/workflows"


def caller(ref, name="pr-check.yml", repo="quiet-node/keel", prefix="    "):
    """Return a caller workflow whose one `uses:` line names a Keel workflow at ref."""
    return (
        "name: Keel\n"
        "on:\n"
        "  pull_request:\n"
        "jobs:\n"
        "  keel:\n"
        f"{prefix}uses: {repo}/.github/workflows/{name}@{ref}\n"
    )


def run_pin(*args, env=None):
    """Run scripts/pin.py with args; return the finished process (bytes output)."""
    return subprocess.run(
        [sys.executable, str(PIN), *args],
        capture_output=True,
        check=False,
        env=env,
    )


def snapshot(root):
    """Return {relative path: file bytes, or the link target for a symlink} for every file under root."""
    found = {}
    for path in sorted(Path(root).rglob("*")):
        if path.is_symlink():
            found[str(path.relative_to(root))] = ("link", os.readlink(path))
        elif path.is_file():
            found[str(path.relative_to(root))] = ("file", path.read_bytes())
        else:
            found[str(path.relative_to(root))] = ("dir", None)
    return found


class ProjectCase(unittest.TestCase):
    """Gives each test a temp project directory and a way to fill its workflows directory."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.project = Path(tmp.name)

    def write(self, name, content):
        """Write content (str or bytes) as .github/workflows/<name> in the project."""
        directory = self.project / WORKFLOWS
        directory.mkdir(parents=True, exist_ok=True)
        data = content.encode("utf-8") if isinstance(content, str) else content
        (directory / name).write_bytes(data)


class CheckTest(ProjectCase):
    def check(self, *flags):
        return run_pin("check", str(self.project), *flags)

    def test_branch_tag_and_short_hash_fail(self):
        self.write("a.yml", caller("main"))
        self.write("b.yml", caller("v1"))
        self.write("c.yaml", caller("abc1234"))
        result = self.check()
        self.assertEqual(result.returncode, 1, result.stderr)
        errors = result.stderr.decode().splitlines()
        self.assertEqual(
            errors,
            [
                f"{WORKFLOWS}/a.yml:6: Keel workflow must be pinned by a 40-character commit hash, found '@main'",
                f"{WORKFLOWS}/b.yml:6: Keel workflow must be pinned by a 40-character commit hash, found '@v1'",
                f"{WORKFLOWS}/c.yaml:6: Keel workflow must be pinned by a 40-character commit hash, found '@abc1234'",
            ],
        )

    def test_near_misses_fail(self):
        bad = {
            "upper.yml": HASH_A.upper(),
            "short.yml": "a" * 39,
            "long.yml": "a" * 41,
            "nonhex.yml": "g" * 40,
            "missing.yml": "",
        }
        for name, ref in bad.items():
            self.write(name, caller(ref))
        result = self.check()
        self.assertEqual(result.returncode, 1)
        for name in bad:
            self.assertIn(f"{WORKFLOWS}/{name}:6:", result.stderr.decode())

    def test_full_hash_passes(self):
        self.write("a.yml", caller(HASH_A))
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, b"")
        self.assertIn(HASH_A, result.stdout.decode())

    def test_every_yaml_spelling_of_the_line_is_read(self):
        self.write("quoted.yml", caller(HASH_A).replace(f"@{HASH_A}", f"@{HASH_A}'").replace("uses: ", "uses: '"))
        self.write("dash.yaml", f"jobs:\n  keel:\n    steps:\n      - uses: quiet-node/keel/.github/workflows/x.yml@{HASH_A} # v1\n")
        self.write("upper-repo.yml", caller("main", repo="Quiet-Node/Keel"))
        result = self.check()
        self.assertEqual(result.returncode, 1)
        self.assertEqual(
            result.stderr.decode().splitlines(),
            [f"{WORKFLOWS}/upper-repo.yml:6: Keel workflow must be pinned by a 40-character commit hash, found '@main'"],
        )

    def test_other_repositories_and_comments_are_ignored(self):
        self.write(
            "other.yml",
            "jobs:\n"
            "  one:\n"
            "    uses: acme/keel-tools/.github/workflows/x.yml@main\n"
            "  two:\n"
            "    uses: quiet-node/keel-fork/.github/workflows/x.yml@main\n"
            "  three:\n"
            "    steps:\n"
            "      - uses: actions/checkout@v4\n"
            "      # uses: quiet-node/keel/.github/workflows/x.yml@main\n"
            "  four:\n"
            "    uses: evil-quiet-node/keel/.github/workflows/x.yml@main\n",
        )
        self.write("keel.yml", caller(HASH_A))
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_keel_repo_option(self):
        self.write("a.yml", caller("main", repo="acme/keel"))
        self.assertEqual(self.check().returncode, 1, "default repo must not match acme/keel")
        self.assertEqual(self.check("--keel-repo", "acme/keel").returncode, 1)
        self.write("a.yml", caller(HASH_A, repo="acme/keel"))
        self.assertEqual(self.check().returncode, 1, "no quiet-node/keel reference exists")
        self.assertEqual(self.check("--keel-repo", "acme/keel").returncode, 0)

    def test_mixed_pins_fail(self):
        self.write("a.yml", caller(HASH_B))
        self.write("b.yml", caller(HASH_A, name="ticket-check.yml"))
        result = self.check()
        self.assertEqual(result.returncode, 1)
        self.assertEqual(
            result.stderr.decode().strip(),
            f"Keel workflows are pinned to different commits: {HASH_A}, {HASH_B}",
        )

    def test_two_references_with_one_hash_pass(self):
        self.write("a.yml", caller(HASH_A))
        self.write("b.yml", caller(HASH_A, name="ticket-check.yml"))
        self.assertEqual(self.check().returncode, 0)

    def test_no_reference_fails(self):
        self.write("a.yml", "name: nothing\non: push\n")
        result = self.check()
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stderr.decode().strip(), "no Keel workflow reference found")

    def test_no_workflows_directory_fails_the_same_way(self):
        result = self.check()
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stderr.decode().strip(), "no Keel workflow reference found")

    def test_missing_project_directory_exits_2(self):
        result = run_pin("check", str(self.project / "nope"))
        self.assertEqual(result.returncode, 2)

    def test_other_yaml_spellings_fail_closed(self):
        path = "quiet-node/keel/.github/workflows/ticket-check.yml"
        spellings = {
            "flow-mapping-tag": (f"    c: {{uses: {path}@v1}}\n", 6),
            "flow-mapping-hash": (f"    c: {{uses: {path}@{HASH_A}}}\n", 6),
            "quoted-key": (f'    "uses": {path}@main\n', 6),
            "space-before-colon": (f"    uses : {path}@main\n", 6),
            "value-on-next-line": (f"    uses:\n      {path}@main\n", 7),
            "folded-scalar": (f"    uses: >-\n      {path}@main\n", 7),
            "anchor": (f"    uses: &pin {path}@main\n", 6),
            "run-line": (f"    steps:\n      - run: echo {path}@main\n", 7),
            "trailing-comment": (f"    uses: ./local.yml # {path}@main\n", 6),
            "second-reference-after-a-pinned-one": (f"    uses: {path}@{HASH_A} }}, c: {{ uses: {path}@main }}\n", 6),
            "second-reference-after-a-bad-one": (f"    uses: {path}@v1 }}, c: {{ uses: {path}@{HASH_A} }}\n", 6),
            "second-reference-in-a-comment": (f"    uses: {path}@{HASH_A} # was {path}@main\n", 6),
        }
        for name, (line, expected) in spellings.items():
            with self.subTest(spelling=name):
                self.write("ok.yml", caller(HASH_A))
                self.write("odd.yml", "name: odd\non: push\njobs:\n  one:\n    needs: []\n" + line)
                result = self.check()
                self.assertEqual(result.returncode, 1, result.stdout)
                errors = result.stderr.decode().splitlines()
                self.assertEqual(len(errors), 1, errors)
                self.assertTrue(errors[0].startswith(f"{WORKFLOWS}/odd.yml:{expected}: Keel workflow reference"), errors)
                self.assertEqual(result.stdout, b"")

    def test_only_unrecognized_spelling_is_not_reported_as_missing(self):
        self.write("odd.yml", "jobs:\n  one: {uses: quiet-node/keel/.github/workflows/x.yml@main}\n")
        result = self.check()
        self.assertEqual(result.returncode, 1)
        self.assertNotIn("no Keel workflow reference found", result.stderr.decode())
        self.assertIn("odd.yml:2:", result.stderr.decode())

    def test_unreadable_workflows_directory_exits_2(self):
        self.write("a.yml", caller(HASH_A))
        directory = self.project / WORKFLOWS
        directory.chmod(0)
        self.addCleanup(directory.chmod, 0o755)
        if os.access(directory, os.R_OK):
            self.skipTest("running as a user that can read any directory")
        result = self.check()
        self.assertEqual(result.returncode, 2)
        self.assertNotIn(b"Traceback", result.stderr)


class MoveTest(ProjectCase):
    def move(self, to, *flags):
        return run_pin("move", str(self.project), "--to", to, *flags)

    def test_rewrites_only_the_hash(self):
        crlf = caller("main").replace("\n", "\r\n").encode()
        no_newline = caller(HASH_A, name="ticket-check.yml").rstrip("\n").encode()
        bystander = b"name: other\non: push\njobs: {}\n\xff\xfe\n"
        commented = (
            f"jobs:\n  one:\n    uses: 'quiet-node/keel/.github/workflows/x.yml@{HASH_A}' # keep me\n"
            "  two:\n    uses: actions/checkout@v4\n"
        ).encode()
        self.write("crlf.yml", crlf)
        self.write("nonewline.yaml", no_newline)
        self.write("bystander.yml", bystander)
        self.write("commented.yml", commented)
        (self.project / WORKFLOWS / "notes.txt").write_text(caller("main"))
        before = snapshot(self.project)

        result = self.move(HASH_B)

        self.assertEqual(result.returncode, 0, result.stderr)
        after = snapshot(self.project)
        self.assertEqual(set(after), set(before), "no file may be created or removed")
        expected = dict(before)
        expected[f"{WORKFLOWS}/crlf.yml"] = ("file", crlf.replace(b"@main", b"@" + HASH_B.encode()))
        expected[f"{WORKFLOWS}/nonewline.yaml"] = ("file", no_newline.replace(HASH_A.encode(), HASH_B.encode()))
        expected[f"{WORKFLOWS}/commented.yml"] = ("file", commented.replace(HASH_A.encode(), HASH_B.encode()))
        self.assertEqual(after, expected)

    def test_prints_a_unified_diff(self):
        self.write("a.yml", caller(HASH_A))
        result = self.move(HASH_B)
        out = result.stdout.decode().splitlines()
        self.assertEqual(result.returncode, 0)
        self.assertTrue(any(line.startswith("--- ") and "a.yml" in line for line in out), out)
        self.assertTrue(any(line.startswith("+++ ") and "a.yml" in line for line in out), out)
        self.assertIn(f"-    uses: quiet-node/keel/.github/workflows/pr-check.yml@{HASH_A}", out)
        self.assertIn(f"+    uses: quiet-node/keel/.github/workflows/pr-check.yml@{HASH_B}", out)

    def test_idempotent(self):
        self.write("a.yml", caller(HASH_A))
        self.write("b.yml", caller(HASH_A, name="ticket-check.yml"))
        self.assertEqual(self.move(HASH_B).returncode, 0)
        after_first = snapshot(self.project)
        mtimes = {p: p.stat().st_mtime_ns for p in (self.project / WORKFLOWS).iterdir()}
        second = self.move(HASH_B)
        self.assertEqual(second.returncode, 0)
        self.assertEqual(second.stdout, b"")
        self.assertEqual(snapshot(self.project), after_first)
        self.assertEqual({p: p.stat().st_mtime_ns for p in (self.project / WORKFLOWS).iterdir()}, mtimes)

    def test_rejects_bad_hash_and_writes_nothing(self):
        self.write("a.yml", caller(HASH_A))
        before = snapshot(self.project)
        for bad in ["abc1234", HASH_B.upper(), "b" * 41, "b" * 39, "g" * 40, "main", "v1", ""]:
            with self.subTest(to=bad):
                result = self.move(bad)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertEqual(result.stdout, b"")
                self.assertEqual(snapshot(self.project), before)

    def test_symlink_refused(self):
        self.write("real.yml", caller(HASH_A))
        target = self.project / "elsewhere.yml"
        target.write_text(caller(HASH_A))
        (self.project / WORKFLOWS / "linked.yml").symlink_to(target)
        before = snapshot(self.project)
        result = self.move(HASH_B)
        self.assertEqual(result.returncode, 2)
        self.assertIn("linked.yml", result.stderr.decode())
        self.assertEqual(result.stdout, b"")
        self.assertEqual(snapshot(self.project), before, "nothing may be written, not even the regular file")

    def test_dangling_symlink_and_symlinked_directory_refused(self):
        self.write("real.yml", caller(HASH_A))
        (self.project / WORKFLOWS / "dangling.yaml").symlink_to(self.project / "missing")
        before = snapshot(self.project)
        result = self.move(HASH_B)
        self.assertEqual(result.returncode, 2)
        self.assertIn("dangling.yaml", result.stderr.decode())
        self.assertEqual(snapshot(self.project), before)

        with tempfile.TemporaryDirectory() as other:
            project = Path(other) / "project"
            outside = Path(other) / "outside"
            (project / ".github").mkdir(parents=True)
            outside.mkdir()
            (outside / "a.yml").write_text(caller(HASH_A))
            (project / ".github" / "workflows").symlink_to(outside)
            result = run_pin("move", str(project), "--to", HASH_B)
            self.assertEqual(result.returncode, 2)
            self.assertEqual((outside / "a.yml").read_text(), caller(HASH_A))

    def test_read_only_file_is_reported_and_nothing_else_written(self):
        self.write("a.yml", caller(HASH_A))
        self.write("b.yml", caller(HASH_A, name="ticket-check.yml"))
        locked = self.project / WORKFLOWS / "b.yml"
        locked.chmod(stat.S_IRUSR)
        self.addCleanup(locked.chmod, stat.S_IRUSR | stat.S_IWUSR)
        if os.access(locked, os.W_OK):
            self.skipTest("running as a user that can write read-only files")
        before = snapshot(self.project)
        result = self.move(HASH_B)
        self.assertEqual(result.returncode, 2)
        self.assertIn("b.yml", result.stderr.decode())
        self.assertEqual(snapshot(self.project), before, "the writable file must stay untouched too")

    def test_unrecognized_spelling_refused_and_nothing_written(self):
        self.write("a.yml", caller(HASH_A))
        self.write("b.yml", "jobs:\n  one: {uses: quiet-node/keel/.github/workflows/x.yml@v1}\n")
        before = snapshot(self.project)
        result = self.move(HASH_B)
        self.assertEqual(result.returncode, 2)
        self.assertIn(f"{WORKFLOWS}/b.yml:2:", result.stderr.decode())
        self.assertEqual(result.stdout, b"")
        self.assertEqual(snapshot(self.project), before)

    def test_two_references_on_one_line_are_refused(self):
        path = "quiet-node/keel/.github/workflows/ticket-check.yml"
        self.write("a.yml", f"jobs:\n  one:\n    uses: {path}@{HASH_A} }}, c: {{ uses: {path}@main }}\n")
        self.write("b.yml", caller(HASH_A))
        before = snapshot(self.project)
        result = self.move(HASH_B)
        self.assertEqual(result.returncode, 2)
        self.assertIn(f"{WORKFLOWS}/a.yml:3:", result.stderr.decode())
        self.assertEqual(snapshot(self.project), before)

    def test_non_utf8_to_exits_2_without_a_traceback(self):
        self.write("a.yml", caller(HASH_A))
        before = snapshot(self.project)
        result = self.move("\udcff" + "b" * 39)
        self.assertEqual(result.returncode, 2)
        self.assertNotIn(b"Traceback", result.stderr)
        self.assertEqual(snapshot(self.project), before)

    def test_a_hard_link_is_not_written_through(self):
        self.write("a.yml", caller(HASH_A))
        outside = self.project / "outside.yml"
        os.link(self.project / WORKFLOWS / "a.yml", outside)
        result = self.move(HASH_B)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(outside.read_text(), caller(HASH_A))
        self.assertEqual((self.project / WORKFLOWS / "a.yml").read_text(), caller(HASH_B))

    def test_file_mode_is_kept(self):
        self.write("a.yml", caller(HASH_A))
        path = self.project / WORKFLOWS / "a.yml"
        path.chmod(0o640)
        self.assertEqual(self.move(HASH_B).returncode, 0)
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o640)

    def test_unreadable_workflows_directory_exits_2(self):
        self.write("a.yml", caller(HASH_A))
        directory = self.project / WORKFLOWS
        directory.chmod(0)
        self.addCleanup(directory.chmod, 0o755)
        if os.access(directory, os.R_OK):
            self.skipTest("running as a user that can read any directory")
        result = self.move(HASH_B)
        self.assertEqual(result.returncode, 2)
        self.assertNotIn(b"Traceback", result.stderr)

    def test_no_reference_fails_and_writes_nothing(self):
        self.write("a.yml", "name: nothing\n")
        before = snapshot(self.project)
        result = self.move(HASH_B)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stderr.decode().strip(), "no Keel workflow reference found")
        self.assertEqual(snapshot(self.project), before)

    def test_keel_repo_option(self):
        self.write("a.yml", caller(HASH_A, repo="acme/keel") + caller(HASH_A))
        result = self.move(HASH_B, "--keel-repo", "acme/keel")
        self.assertEqual(result.returncode, 0)
        text = (self.project / WORKFLOWS / "a.yml").read_text()
        self.assertEqual(text.count(HASH_B), 1)
        self.assertEqual(text.count(HASH_A), 1)

    def test_no_git_or_subprocess_import(self):
        tree = ast.parse(PIN.read_text(encoding="utf-8"))
        imported = set()
        calls = set()
        strings = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                imported.add((node.module or "").split(".")[0])
            elif isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "os":
                calls.add(node.attr)
            elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                strings.add(node.value)
        self.assertFalse(imported & {"subprocess", "pty", "shlex", "multiprocessing", "ctypes"}, imported)
        self.assertFalse({c for c in calls if c in {"system", "popen", "fork", "startfile"} or c.startswith(("exec", "spawn"))}, calls)
        self.assertFalse({s for s in strings if s.strip().lower() in {"git", ".git"}}, strings)

    def test_never_runs_git_even_if_one_is_on_the_path(self):
        self.write("a.yml", caller(HASH_A))
        with tempfile.TemporaryDirectory() as bin_dir:
            marker = Path(bin_dir) / "git-was-run"
            fake = Path(bin_dir) / "git"
            fake.write_text(f"#!/bin/sh\ntouch '{marker}'\n")
            fake.chmod(0o755)
            env = dict(os.environ, PATH=bin_dir + os.pathsep + os.environ.get("PATH", ""))
            result = run_pin("move", str(self.project), "--to", HASH_B, env=env)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertFalse(marker.exists())
        self.assertFalse((self.project / ".git").exists())


if __name__ == "__main__":
    unittest.main()
