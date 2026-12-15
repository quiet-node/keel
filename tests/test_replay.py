"""Tests for scripts/replay.py: the replay of a frozen review design on known defects."""

import ast
import contextlib
import hashlib
import io
import itertools
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import replay  # noqa: E402

HEX_A = "a" * 40
HEX_B = "b" * 40

# Stands in for a review design: records what it saw, then writes a canned round record.
FAKE_DESIGN = """\
import json, os, subprocess, sys
canned, log, mode = sys.argv[1], sys.argv[2], sys.argv[3]
git_head = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
json.dump({
    "cwd": os.getcwd(),
    "git_head": git_head,
    "base": os.environ.get("KEEL_REPLAY_BASE"),
    "head": os.environ.get("KEEL_REPLAY_HEAD"),
    "out": os.environ.get("KEEL_REPLAY_OUT"),
    "ticket": os.environ.get("KEEL_REPLAY_TICKET"),
    "head_dir": os.environ.get("KEEL_REPLAY_HEAD_DIR"),
    "advisor_off": os.environ.get("CLAUDE_CODE_DISABLE_ADVISOR_TOOL"),
    "memory_off": os.environ.get("CLAUDE_CODE_DISABLE_AUTO_MEMORY"),
    "cwd_file": open("a.txt").read(),
    "head_dir_git_head": subprocess.run(
        ["git", "-C", os.environ["KEEL_REPLAY_HEAD_DIR"], "rev-parse", "HEAD"], capture_output=True, text=True
    ).stdout.strip(),
    "head_dir_file": open(os.path.join(os.environ["KEEL_REPLAY_HEAD_DIR"], "a.txt")).read(),
    "head_dir_writable": os.access(os.environ["KEEL_REPLAY_HEAD_DIR"], os.W_OK)
    or os.access(os.path.join(os.environ["KEEL_REPLAY_HEAD_DIR"], "a.txt"), os.W_OK),
}, open(log, "w"))
if mode in ("badbytes", "badbytes_ok"):
    sys.stdout.buffer.write(b"\\xff\\xfe")
    sys.stderr.buffer.write(b"\\xff\\xfe")
    sys.stdout.flush()
    sys.stderr.flush()
    if mode == "badbytes":
        sys.exit(1)
if mode == "norecord":
    sys.exit(0)
record = json.load(open(canned))
record["head"] = os.environ["KEEL_REPLAY_HEAD"]
if mode == "notokens":
    del record["agents"][0]["tokens"]
if mode == "wronghead":
    record["head"] = "f" * 40
text = "{not json" if mode == "badjson" else json.dumps(record)
if mode == "deepjson":
    text = "[" * 200000
if mode == "badutf8record":
    open(os.environ["KEEL_REPLAY_OUT"], "wb").write(b"\\xff\\xfe")
else:
    open(os.environ["KEEL_REPLAY_OUT"], "w").write(text)
sys.exit(3 if mode == "exit3" else 0)
"""


_claim_ids = itertools.count(1)


def claim(file="src/a.rs", line=10, text="the sum drops a row", grade="defect", status="confirmed"):
    """Return a record claim; a status other than confirmed or refuted makes it an open claim."""
    result = {
        "id": f"c{next(_claim_ids)}",
        "seat": "correctness",
        "text": text,
        "grade": grade,
        "owned_by_pr": True,
        "file": file,
        "line": line,
    }
    if status in ("confirmed", "refuted"):
        result["verdict"] = {"outcome": status, "evidence": {"kind": "command", "command": "cargo test sum"}}
    else:
        result["grade"] = "open"
        result["open_reason"] = "not reproduced"
    return result


def record(claims=(), tokens=(100,), head=HEX_A):
    """Return a valid round record whose agents used the given token counts."""
    claims = list(claims)
    blocking = any(
        c["grade"] == "open" or (c["grade"] == "defect" and c["verdict"]["outcome"] == "confirmed") for c in claims
    )
    return {
        "round": 1,
        "round_cap": 3,
        "head": head,
        "classes": ["code"],
        "panel": "interim",
        "agents": [
            {"seat": f"seat{i}", "model_id": "claude-opus-5-5", "effort": "high", "tokens": count}
            for i, count in enumerate(tokens)
        ],
        "claims": claims,
        "refutations": [
            {"claim": c["id"], "run": "cargo test sum", "step_reaching_state": "call sum"}
            for c in claims
            if c.get("verdict", {}).get("outcome") == "refuted"
        ],
        "contests": [],
        "fixes": [],
        "result": "not_clean" if blocking else "clean",
    }


def defect_entry(id="D1", **overrides):
    """Return a corpus defect entry as JSON-ready data."""
    entry = {
        "id": id,
        "pr": 7,
        "base": HEX_A,
        "head": HEX_B,
        "locations": [{"file": "src/a.rs"}],
        "ticket_file": "ticket.md",
    }
    entry.update(overrides)
    return entry


def control_entry(id="C1", **overrides):
    """Return a corpus control entry as JSON-ready data."""
    entry = {"id": id, "pr": 8, "base": HEX_A, "head": HEX_B, "ticket_file": "ticket.md"}
    entry.update(overrides)
    return entry


def write_corpus(directory, defects, controls):
    """Write a corpus and its ticket file into directory; return the corpus path."""
    directory = Path(directory)
    (directory / "ticket.md").write_text("ticket\n", encoding="utf-8")
    path = directory / "corpus.json"
    path.write_text(json.dumps({"defects": defects, "controls": controls}), encoding="utf-8")
    return path


def load_one_defect(**overrides):
    """Load a corpus holding one defect and return that defect."""
    with tempfile.TemporaryDirectory() as tmp:
        corpus = replay.load_corpus(write_corpus(tmp, [defect_entry(**overrides)], []))
    return corpus.defects[0]


def frozen_sha(directory, names):
    """Compute the freeze hash of the spec: sorted files as path, NUL, content, NUL."""
    digest = hashlib.sha256()
    for name in sorted(names):
        digest.update(name.encode() + b"\0" + (Path(directory) / name).read_bytes() + b"\0")
    return digest.hexdigest()


def write_design(directory, name, command, prompts=None):
    """Write prompt files and a frozen design file; return the design path."""
    directory = Path(directory)
    prompts = prompts or {f"{name}.md": f"prompt of {name}\n"}
    for filename, text in prompts.items():
        (directory / filename).write_text(text, encoding="utf-8")
    path = directory / f"{name}.json"
    path.write_text(
        json.dumps(
            {
                "name": name,
                "command": command,
                "frozen_files": list(prompts),
                "frozen_sha256": frozen_sha(directory, prompts),
            }
        ),
        encoding="utf-8",
    )
    return path


def git(repo, *args):
    """Run git in repo and return its stripped standard output."""
    return subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false", *args],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


class RepoCase(unittest.TestCase):
    """A temporary repository with two commits and a fake design command."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.repo = root / "repo"
        self.repo.mkdir()
        git(self.repo, "init", "-q", "-b", "main")
        (self.repo / "a.txt").write_text("one\n", encoding="utf-8")
        git(self.repo, "add", "a.txt")
        git(self.repo, "commit", "-q", "-m", "first")
        self.first = git(self.repo, "rev-parse", "HEAD")
        (self.repo / "a.txt").write_text("two\n", encoding="utf-8")
        git(self.repo, "commit", "-q", "-am", "second")
        self.second = git(self.repo, "rev-parse", "HEAD")
        self.work = root / "work"
        self.work.mkdir()
        self.out = self.work / "out"
        self.log = self.work / "log.json"
        (self.work / "fake.py").write_text(FAKE_DESIGN, encoding="utf-8")
        self.canned = self.work / "canned.json"
        self.canned.write_text(json.dumps(record([claim()], (300, 200))), encoding="utf-8")

    def command(self, mode="ok"):
        """Return the fake design's command in the given mode."""
        return [sys.executable, str(self.work / "fake.py"), str(self.canned), str(self.log), mode]

    def corpus(self, defects=None, controls=None):
        """Load a corpus whose defects and controls sit on the first commit."""
        defects = defects if defects is not None else [defect_entry(base=self.first, head=self.first)]
        controls = controls if controls is not None else []
        return replay.load_corpus(write_corpus(self.work, defects, controls))

    def design(self, name="interim", mode="ok"):
        """Load a frozen design that runs the fake command."""
        return replay.load_design(write_design(self.work, name, self.command(mode)))

    def run_once(self, mode="ok", entry=None):
        """Run the fake design once on the first defect and return the result."""
        corpus = self.corpus()
        return replay.execute_run(self.repo, self.design(mode=mode), entry or corpus.defects[0], 1, self.out)

    def worktrees(self):
        """Return the paths git lists as worktrees of the repository."""
        listing = git(self.repo, "worktree", "list", "--porcelain")
        return [line.split(" ", 1)[1] for line in listing.splitlines() if line.startswith("worktree ")]


class CorpusTest(unittest.TestCase):
    def load(self, defects, controls):
        with tempfile.TemporaryDirectory() as tmp:
            return replay.load_corpus(write_corpus(tmp, defects, controls))

    def test_valid_corpus_loads(self):
        corpus = self.load(
            [defect_entry("D1", match_regex="sum"), defect_entry("D2")],
            [control_entry("C1")],
        )
        self.assertEqual([d.id for d in corpus.defects], ["D1", "D2"])
        self.assertEqual([c.id for c in corpus.controls], ["C1"])
        self.assertEqual(corpus.defects[0].head, HEX_B)
        self.assertEqual(corpus.defects[0].pr, 7)
        self.assertEqual(corpus.defects[0].match_regex, "sum")

    def test_short_head_rejected(self):
        with self.assertRaises(replay.ReplayError) as caught:
            self.load([defect_entry("E05", head="abc123")], [])
        self.assertEqual(str(caught.exception), "corpus: defect 'E05': head must be 40 hex characters")

    def test_duplicate_id_rejected(self):
        with self.assertRaises(replay.ReplayError) as caught:
            self.load([defect_entry("D1")], [control_entry("D1")])
        self.assertIn("'D1'", str(caught.exception))
        self.assertIn("unique", str(caught.exception))

    def test_defect_without_files_rejected(self):
        for locations in ([], None):
            entry = defect_entry("D3", locations=locations)
            with self.assertRaises(replay.ReplayError) as caught:
                self.load([entry], [])
            self.assertEqual(
                str(caught.exception), "corpus: defect 'D3': locations must hold at least one location"
            )

    def test_location_needs_a_file(self):
        with self.assertRaises(replay.ReplayError) as caught:
            self.load([defect_entry("D4", locations=[{"line_ranges": [[1, 2]]}])], [])
        self.assertIn("defect 'D4': locations[0].file", str(caught.exception))

    def test_bad_line_ranges_rejected(self):
        for ranges in ([[5, 2]], [[0, 3]], [[1]], [], "1-2", [[1, "x"]]):
            entry = defect_entry("D5", locations=[{"file": "src/a.rs", "line_ranges": ranges}])
            with self.assertRaises(replay.ReplayError, msg=repr(ranges)) as caught:
                self.load([entry], [])
            self.assertIn("defect 'D5': locations[0].line_ranges", str(caught.exception))

    def test_invalid_regex_rejected(self):
        with self.assertRaises(replay.ReplayError) as caught:
            self.load([defect_entry("D6", match_regex="(")], [])
        self.assertIn("defect 'D6': match_regex", str(caught.exception))

    def test_missing_field_names_id_and_field(self):
        entry = control_entry("C9")
        del entry["base"]
        with self.assertRaises(replay.ReplayError) as caught:
            self.load([defect_entry()], [entry])
        self.assertEqual(str(caught.exception), "corpus: control 'C9': base must be 40 hex characters")

    def test_missing_ticket_file_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = write_corpus(tmp, [defect_entry(ticket_file="nope.md")], [])
            with self.assertRaises(replay.ReplayError) as caught:
                replay.load_corpus(path)
        self.assertIn("defect 'D1': ticket_file", str(caught.exception))

    def test_unknown_keys_ignored(self):
        corpus = self.load(
            [defect_entry("D1", claim="why", class_="money", locations=[{"file": "src/a.rs", "line": 4, "range": [1, 2]}])],
            [control_entry("C1", title="clean")],
        )
        self.assertEqual(corpus.defects[0].locations[0].file, "src/a.rs")
        self.assertEqual(corpus.defects[0].locations[0].line_ranges, ())

    def test_ranges_belong_to_their_file(self):
        defect = load_one_defect(
            locations=[
                {"file": "src/a.rs", "line_ranges": [[1, 5], [20, 30]]},
                {"file": "src/b.rs"},
            ]
        )
        self.assertEqual(defect.locations[0].line_ranges, ((1, 5), (20, 30)))
        self.assertEqual(defect.locations[1].line_ranges, ())

    def test_ticket_path_is_resolved_against_corpus_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            corpus = replay.load_corpus(write_corpus(tmp, [defect_entry()], []))
            self.assertEqual(corpus.defects[0].ticket, Path(tmp) / "ticket.md")


class DesignTest(unittest.TestCase):
    def test_hash_matches(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = write_design(tmp, "interim", ["x"], {"b.md": "bee", "a.md": "ay"})
            design = replay.load_design(path)
            expected = hashlib.sha256(b"a.md\0ay\0b.md\0bee\0").hexdigest()
            self.assertEqual(replay.frozen_hash(design), expected)
            self.assertEqual(design.frozen_sha256, expected)
            replay.check_frozen(design)

    def test_file_order_does_not_change_the_hash(self):
        with tempfile.TemporaryDirectory() as tmp:
            first = replay.load_design(write_design(tmp, "one", ["x"], {"a.md": "1", "b.md": "2"}))
            second = replay.load_design(write_design(tmp, "two", ["x"], {"b.md": "2", "a.md": "1"}))
            self.assertEqual(replay.frozen_hash(first), replay.frozen_hash(second))

    def test_changed_prompt_refuses_to_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            marker = root / "ran"
            command = [sys.executable, "-c", f"open({str(marker)!r}, 'w')"]
            corpus = write_corpus(root, [defect_entry()], [])
            interim = write_design(root, "interim", command)
            candidate = write_design(root, "candidate", command)
            before = frozen_sha(root, ["candidate.md"])
            (root / "candidate.md").write_text("edited\n", encoding="utf-8")
            after = frozen_sha(root, ["candidate.md"])
            stderr = io.StringIO()
            with contextlib.redirect_stderr(stderr):
                code = replay.main(
                    ["--corpus", str(corpus), "--design", str(interim), "--design", str(candidate),
                     "--out-dir", str(root / "out"), "--repo", str(root)]
                )
            self.assertEqual(code, 2)
            self.assertIn(f"design 'candidate' is not frozen: expected {before}, found {after}", stderr.getvalue())
            self.assertFalse(marker.exists())

    def test_missing_frozen_file_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = write_design(tmp, "interim", ["x"])
            (Path(tmp) / "interim.md").unlink()
            with self.assertRaises(replay.ReplayError) as caught:
                replay.check_frozen(replay.load_design(path))
        self.assertIn("design 'interim'", str(caught.exception))

    def test_bad_design_fields_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = write_design(tmp, "interim", ["x"])
            data = json.loads(path.read_text())
            for key, value in (("command", []), ("command", "run"), ("frozen_files", []), ("name", "")):
                bad = dict(data, **{key: value})
                path.write_text(json.dumps(bad), encoding="utf-8")
                with self.assertRaises(replay.ReplayError, msg=key):
                    replay.load_design(path)


class PlanTest(unittest.TestCase):
    def test_run_count(self):
        with tempfile.TemporaryDirectory() as tmp:
            defects = [defect_entry(f"D{i}") for i in range(3)]
            controls = [control_entry(f"C{i}") for i in range(2)]
            corpus = replay.load_corpus(write_corpus(tmp, defects, controls))
            designs = [replay.load_design(write_design(tmp, name, ["x"])) for name in ("interim", "candidate")]
            self.assertEqual(replay.plan_count(corpus, designs, 3), 30)

    def test_script_runs_as_a_command_without_path_injection(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            corpus = write_corpus(root, [defect_entry("D1")], [control_entry("C1")])
            design = write_design(root, "interim", ["x"])
            env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
            done = subprocess.run(
                [sys.executable, str(ROOT / "scripts" / "replay.py"), "--plan", "--corpus", str(corpus),
                 "--design", str(design), "--runs", "3"],
                cwd=root, env=env, capture_output=True, text=True,
            )
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("6 runs", done.stdout)

    def test_plan_runs_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            marker = root / "ran"
            command = [sys.executable, "-c", f"open({str(marker)!r}, 'w')"]
            corpus = write_corpus(
                root, [defect_entry(f"D{i}") for i in range(3)], [control_entry(f"C{i}") for i in range(2)]
            )
            designs = [write_design(root, name, command) for name in ("interim", "candidate")]
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                code = replay.main(
                    ["--plan", "--corpus", str(corpus), "--design", str(designs[0]), "--design", str(designs[1]),
                     "--runs", "3"]
                )
            self.assertEqual(code, 0)
            self.assertIn("30 runs", stdout.getvalue())
            self.assertFalse(marker.exists())
            self.assertFalse((root / "out").exists())


class SealTest(RepoCase):
    def test_session_cwd_is_the_base_checkout(self):
        entry = self.corpus([defect_entry(base=self.first, head=self.second)]).defects[0]
        replay.execute_run(self.repo, self.design(), entry, 1, self.out)
        seen = json.loads(self.log.read_text())
        self.assertEqual(seen["git_head"], self.first)
        self.assertEqual(seen["cwd_file"], "one\n")
        self.assertNotEqual(Path(seen["cwd"]).resolve(), self.repo.resolve())

    def test_head_files_are_a_separate_read_only_checkout(self):
        entry = self.corpus([defect_entry(base=self.first, head=self.second)]).defects[0]
        replay.execute_run(self.repo, self.design(), entry, 1, self.out)
        seen = json.loads(self.log.read_text())
        self.assertEqual(seen["head_dir_git_head"], self.second)
        self.assertEqual(seen["head_dir_file"], "two\n")
        self.assertFalse(seen["head_dir_writable"])
        self.assertNotEqual(Path(seen["head_dir"]).resolve(), Path(seen["cwd"]).resolve())

    def test_both_checkouts_removed(self):
        entry = self.corpus([defect_entry(base=self.first, head=self.second)]).defects[0]
        replay.execute_run(self.repo, self.design(), entry, 1, self.out)
        seen = json.loads(self.log.read_text())
        self.assertFalse(Path(seen["cwd"]).exists())
        self.assertFalse(Path(seen["head_dir"]).exists())
        self.assertEqual([Path(p).resolve() for p in self.worktrees()], [self.repo.resolve()])

    def test_checkouts_removed_when_the_run_fails(self):
        result = self.run_once("exit3")
        self.assertEqual(result.status, "failed")
        seen = json.loads(self.log.read_text())
        self.assertFalse(Path(seen["cwd"]).exists())
        self.assertFalse(Path(seen["head_dir"]).exists())
        self.assertEqual(len(self.worktrees()), 1)

    def test_unknown_head_is_a_failed_run_not_a_crash(self):
        entry = self.corpus([defect_entry(base=self.first, head="c" * 40)]).defects[0]
        result = replay.execute_run(self.repo, self.design(), entry, 1, self.out)
        self.assertEqual(result.status, "failed")
        self.assertIn("worktree", result.reason)
        self.assertEqual(len(self.worktrees()), 1)

    def test_unknown_base_is_a_failed_run_and_leaves_no_checkout(self):
        entry = self.corpus([defect_entry(base="c" * 40, head=self.second)]).defects[0]
        result = replay.execute_run(self.repo, self.design(), entry, 1, self.out)
        self.assertEqual(result.status, "failed")
        self.assertIn("worktree", result.reason)
        self.assertEqual(len(self.worktrees()), 1)

    def test_callers_checkout_untouched(self):
        (self.repo / "scratch.txt").write_text("untracked\n", encoding="utf-8")
        before = (git(self.repo, "rev-parse", "HEAD"), git(self.repo, "status", "--porcelain"))
        entry = self.corpus([defect_entry(base=self.first, head=self.second)]).defects[0]
        replay.execute_run(self.repo, self.design(), entry, 1, self.out)
        after = (git(self.repo, "rev-parse", "HEAD"), git(self.repo, "status", "--porcelain"))
        self.assertEqual(before, after)
        self.assertEqual(git(self.repo, "rev-parse", "HEAD"), self.second)

    def test_environment_variables_set(self):
        entry = self.corpus([defect_entry(base=self.first, head=self.second)]).defects[0]
        replay.execute_run(self.repo, self.design("interim"), entry, 2, self.out)
        seen = json.loads(self.log.read_text())
        self.assertEqual(seen["base"], self.first)
        self.assertEqual(seen["head"], self.second)
        out = Path(seen["out"])
        self.assertTrue(out.is_absolute())
        self.assertEqual(out.parent.resolve(), (self.out / "interim").resolve())
        self.assertTrue(out.exists())
        self.assertEqual(Path(seen["ticket"]), entry.ticket)
        self.assertTrue(Path(seen["head_dir"]).is_absolute())


class IsolationTest(RepoCase):
    def test_advisor_and_auto_memory_are_off_in_every_run(self):
        self.run_once()
        seen = json.loads(self.log.read_text())
        self.assertEqual((seen["advisor_off"], seen["memory_off"]), ("1", "1"))

    def test_the_callers_environment_cannot_turn_them_back_on(self):
        with mock.patch.dict(os.environ, {"CLAUDE_CODE_DISABLE_ADVISOR_TOOL": "0", "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "0"}):
            self.run_once()
        seen = json.loads(self.log.read_text())
        self.assertEqual((seen["advisor_off"], seen["memory_off"]), ("1", "1"))


class RunTest(RepoCase):
    def test_good_run_carries_its_record(self):
        result = self.run_once()
        self.assertEqual(result.status, "ok")
        self.assertIsNone(result.reason)
        self.assertEqual(result.record["claims"][0]["file"], "src/a.rs")
        self.assertEqual((result.design, result.entry_id, result.run), ("interim", "D1", 1))

    def test_nonzero_exit_is_failed(self):
        result = self.run_once("exit3")
        self.assertEqual(result.status, "failed")
        self.assertIn("exit", result.reason)
        self.assertIn("3", result.reason)
        self.assertIsNone(result.record)

    def test_invalid_record_is_failed(self):
        for mode, word in (("notokens", "tokens"), ("badjson", "JSON"), ("norecord", "record"), ("wronghead", "head")):
            result = self.run_once(mode)
            self.assertEqual(result.status, "failed", mode)
            self.assertIn(word, result.reason, mode)
            self.assertIsNone(result.record, mode)

    def test_non_utf8_output_is_a_failed_run_not_a_crash(self):
        result = self.run_once("badbytes")
        self.assertEqual(result.status, "failed")
        self.assertIn("exited 1", result.reason)

    def test_non_utf8_output_of_a_good_run_is_ignored(self):
        self.assertEqual(self.run_once("badbytes_ok").status, "ok")

    def test_non_utf8_record_is_a_failed_run(self):
        result = self.run_once("badutf8record")
        self.assertEqual(result.status, "failed")
        self.assertIn("record", result.reason)

    def test_deeply_nested_record_is_a_failed_run(self):
        result = self.run_once("deepjson")
        self.assertEqual(result.status, "failed")
        self.assertIn("record", result.reason)

    def test_stale_record_is_not_reused(self):
        self.run_once("ok")
        result = self.run_once("norecord")
        self.assertEqual(result.status, "failed")

    def test_unreadable_command_is_failed(self):
        corpus = self.corpus()
        design = replay.load_design(write_design(self.work, "broken", ["/no/such/program"]))
        result = replay.execute_run(self.repo, design, corpus.defects[0], 1, self.out)
        self.assertEqual(result.status, "failed")
        self.assertEqual(len(self.worktrees()), 1)


class MatchTest(unittest.TestCase):
    def test_catch(self):
        defect = load_one_defect(locations=[{"file": "src/a.rs", "line_ranges": [[5, 15]]}], match_regex="drops")
        self.assertTrue(replay.catches(defect, record([claim(file="src/a.rs", line=10, text="the sum drops a row")])))

    def test_suggestion_does_not_catch(self):
        defect = load_one_defect()
        self.assertFalse(replay.catches(defect, record([claim(grade="suggestion")])))

    def test_unconfirmed_claim_does_not_catch(self):
        defect = load_one_defect()
        for status in ("refuted", "open", None):
            self.assertFalse(replay.catches(defect, record([claim(status=status)])), status)

    def test_wrong_file(self):
        defect = load_one_defect()
        self.assertFalse(replay.catches(defect, record([claim(file="src/other.rs")])))

    def test_line_outside_range(self):
        defect = load_one_defect(locations=[{"file": "src/a.rs", "line_ranges": [[5, 15]]}])
        self.assertFalse(replay.catches(defect, record([claim(line=4)])))
        self.assertFalse(replay.catches(defect, record([claim(line=16)])))
        self.assertTrue(replay.catches(defect, record([claim(line=5)])))
        self.assertTrue(replay.catches(defect, record([claim(line=15)])))

    def test_any_range_of_the_file_counts(self):
        defect = load_one_defect(locations=[{"file": "src/a.rs", "line_ranges": [[1, 3], [50, 60]]}])
        self.assertTrue(replay.catches(defect, record([claim(line=55)])))
        self.assertFalse(replay.catches(defect, record([claim(line=20)])))

    def test_no_ranges_means_the_whole_file(self):
        defect = load_one_defect()
        self.assertTrue(replay.catches(defect, record([claim(line=9999)])))

    def test_range_of_another_file_does_not_apply(self):
        defect = load_one_defect(
            locations=[{"file": "src/a.rs", "line_ranges": [[1, 5]]}, {"file": "src/b.rs", "line_ranges": [[100, 200]]}]
        )
        self.assertFalse(replay.catches(defect, record([claim(file="src/a.rs", line=150)])))
        self.assertFalse(replay.catches(defect, record([claim(file="src/b.rs", line=3)])))
        self.assertTrue(replay.catches(defect, record([claim(file="src/b.rs", line=150)])))
        self.assertTrue(replay.catches(defect, record([claim(file="src/a.rs", line=3)])))

    def test_regex_must_match(self):
        defect = load_one_defect(match_regex="(?i)DROPS a row")
        self.assertTrue(replay.catches(defect, record([claim(text="Sum drops a row")])))
        self.assertFalse(replay.catches(defect, record([claim(text="sum is slow")])))

    def test_claim_without_a_location_never_catches_but_counts_as_noise(self):
        defect = load_one_defect()
        bare = claim()
        del bare["file"], bare["line"]
        self.assertFalse(replay.catches(defect, record([bare])))
        self.assertEqual(len(replay.confirmed_defects(record([bare]))), 1)

    def test_claim_without_a_line_matches_only_a_location_without_ranges(self):
        bare = claim()
        del bare["line"]
        self.assertTrue(replay.catches(load_one_defect(), record([bare])))
        ranged = load_one_defect(locations=[{"file": "src/a.rs", "line_ranges": [[1, 5]]}])
        self.assertFalse(replay.catches(ranged, record([bare])))

    def test_one_claim_must_meet_every_condition(self):
        defect = load_one_defect(
            locations=[{"file": "src/a.rs", "line_ranges": [[1, 5]]}], match_regex="drops"
        )
        split = [
            claim(line=3, text="unrelated"),
            claim(line=90, text="drops a row"),
        ]
        self.assertFalse(replay.catches(defect, record(split)))


class MetricsTest(unittest.TestCase):
    def corpus(self, defects, controls):
        with tempfile.TemporaryDirectory() as tmp:
            return replay.load_corpus(write_corpus(tmp, defects, controls))

    def ok(self, design, entry, run, claims=(), tokens=(100,)):
        return replay.RunResult(design, entry, run, "ok", None, record(claims, tokens))

    def failed(self, design, entry, run):
        return replay.RunResult(design, entry, run, "failed", "command exited 1", None)

    def test_catches_k_of_n(self):
        corpus = self.corpus([defect_entry("D1")], [])
        results = [
            self.ok("interim", "D1", 1, [claim()]),
            self.ok("interim", "D1", 2),
            self.ok("interim", "D1", 3, [claim()]),
        ]
        metrics = replay.build_metrics(corpus, ["interim"], 3, results)
        cell = metrics["defects"]["D1"]["interim"]
        self.assertEqual((cell["caught"], cell["runs"], cell["any"]), (2, 3, True))
        self.assertEqual(cell["caught_in_runs"], [1, 3])
        self.assertIn("2/3", replay.render_report(metrics))

    def test_never_caught(self):
        corpus = self.corpus([defect_entry("D1")], [])
        results = [self.ok("interim", "D1", n) for n in (1, 2, 3)]
        cell = replay.build_metrics(corpus, ["interim"], 3, results)["defects"]["D1"]["interim"]
        self.assertEqual((cell["caught"], cell["any"]), (0, False))

    def test_failed_run_catches_nothing_and_is_listed(self):
        corpus = self.corpus([defect_entry("D1")], [])
        results = [self.ok("interim", "D1", 1, [claim()]), self.failed("interim", "D1", 2), self.ok("interim", "D1", 3)]
        metrics = replay.build_metrics(corpus, ["interim"], 3, results)
        self.assertEqual(metrics["defects"]["D1"]["interim"]["caught"], 1)
        self.assertEqual(
            metrics["failed_runs"],
            [{"design": "interim", "entry": "D1", "run": 2, "reason": "command exited 1"}],
        )
        report = replay.render_report(metrics)
        self.assertIn("command exited 1", report)

    def test_control_noise(self):
        corpus = self.corpus([], [control_entry("C1")])
        results = [
            self.ok("interim", "C1", 1, [claim(), claim(line=2)]),
            self.ok("interim", "C1", 2, [claim(), claim(grade="suggestion"), claim(status="refuted")]),
            self.ok("interim", "C1", 3),
        ]
        cell = replay.build_metrics(corpus, ["interim"], 3, results)["controls"]["C1"]["interim"]
        self.assertEqual(cell["counts"], [2, 1, 0])
        self.assertEqual((cell["mean"], cell["min"], cell["max"]), (1, 0, 2))

    def test_tokens_per_pr(self):
        corpus = self.corpus([defect_entry("D1")], [control_entry("C1")])
        results = [
            self.ok("interim", "D1", 1, tokens=(600, 400)),
            self.ok("interim", "D1", 2, tokens=(1200,)),
            self.ok("interim", "D1", 3, tokens=(500, 300, 300)),
        ]
        tokens = replay.build_metrics(corpus, ["interim"], 3, results)["designs"]["interim"]["tokens"]
        self.assertEqual((tokens["mean"], tokens["min"], tokens["max"]), (1100, 1000, 1200))

    def test_tokens_skip_failed_runs(self):
        corpus = self.corpus([defect_entry("D1")], [])
        results = [self.ok("interim", "D1", 1, tokens=(1000,)), self.failed("interim", "D1", 2)]
        design = replay.build_metrics(corpus, ["interim"], 2, results)["designs"]["interim"]
        self.assertEqual((design["tokens"]["mean"], design["tokens"]["runs"]), (1000, 1))
        self.assertEqual(design["failed"], 1)


class CompareTest(unittest.TestCase):
    def setUp(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.corpus = replay.load_corpus(write_corpus(tmp, [defect_entry("D1"), defect_entry("D2")], []))

    def metrics(self, baseline, candidate):
        """Build metrics from {entry: [(claims, tokens), ...]} for each design."""
        results = []
        for name, plan in (("interim", baseline), ("candidate", candidate)):
            for entry, runs in plan.items():
                for n, (claims, tokens) in enumerate(runs, 1):
                    results.append(replay.RunResult(name, entry, n, "ok", None, record(claims, tokens)))
        return replay.build_metrics(self.corpus, ["interim", "candidate"], 2, results)

    def test_missed_defects_listed(self):
        metrics = self.metrics(
            {"D1": [([claim()], (100,)), ([], (100,))], "D2": [([claim()], (100,)), ([claim()], (100,))]},
            {"D1": [([], (100,)), ([], (100,))], "D2": [([claim()], (100,)), ([], (100,))]},
        )
        self.assertEqual(metrics["comparisons"][0]["missed_defects"], ["D1"])
        self.assertIn("Defects the baseline caught that the candidate never caught: D1", replay.render_report(metrics))

    def test_no_missed_defects(self):
        both = {"D1": [([claim()], (100,))] * 2, "D2": [([claim()], (100,))] * 2}
        metrics = self.metrics(both, both)
        self.assertEqual(metrics["comparisons"][0]["missed_defects"], [])
        self.assertIn("Defects the baseline caught that the candidate never caught: none", replay.render_report(metrics))

    def test_token_flag(self):
        cheap = {"D1": [([], (100,))] * 2}
        dear = {"D1": [([], (101,))] * 2}
        flagged = replay.render_report(self.metrics(cheap, dear))
        self.assertIn("tokens: candidate mean higher than baseline", flagged)
        for baseline, candidate in ((dear, cheap), (cheap, cheap)):
            self.assertNotIn("candidate mean higher", replay.render_report(self.metrics(baseline, candidate)))

    def test_no_verdict_line(self):
        report = replay.render_report(
            self.metrics({"D1": [([claim()], (100,))] * 2}, {"D1": [([], (900,))] * 2})
        ).lower()
        for word in ("adopt", "recommend", "verdict", "replace", "should", "drop the seat"):
            self.assertNotIn(word, report)

    def test_one_design_has_no_comparison(self):
        results = [replay.RunResult("interim", "D1", 1, "ok", None, record())]
        metrics = replay.build_metrics(self.corpus, ["interim"], 1, results)
        self.assertEqual(metrics["comparisons"], [])


class OutputTest(RepoCase):
    def run_main(self, *extra, defects=None, controls=None, mode="ok"):
        """Run the whole tool on the first commit with two designs; return code, stdout, stderr."""
        corpus = write_corpus(
            self.work,
            defects if defects is not None else [defect_entry("D1", base=self.first, head=self.first)],
            controls if controls is not None else [control_entry("C1", base=self.first, head=self.second)],
        )
        interim = write_design(self.work, "interim", self.command(mode))
        candidate = write_design(self.work, "candidate", self.command(mode))
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = replay.main(
                ["--corpus", str(corpus), "--design", str(interim), "--design", str(candidate),
                 "--runs", "2", "--out-dir", str(self.out), "--repo", str(self.repo), *extra]
            )
        return code, stdout.getvalue(), stderr.getvalue()

    def test_report_sections(self):
        code, stdout, _ = self.run_main()
        self.assertEqual(code, 0)
        self.assertTrue(stdout.startswith("8 runs"))
        for heading in ("## Defects", "## Controls", "## Tokens per pull request", "## Comparison", "## Failed runs"):
            self.assertIn(heading, stdout)
        self.assertIn("2/2", stdout)

    def test_a_run_with_non_utf8_output_does_not_stop_the_replay(self):
        code, stdout, _ = self.run_main(mode="badbytes")
        self.assertEqual(code, 0)
        self.assertIn("## Failed runs", stdout)
        self.assertEqual(len(json.loads((self.out / "runs.json").read_text())), 8)
        self.assertTrue((self.out / "metrics.json").exists())

    def test_design_edited_during_the_replay_stops_it(self):
        prompt = self.work / "mutating.md"
        counter = self.work / "count"
        script = f"open({str(prompt)!r}, 'a').write('x'); open({str(counter)!r}, 'a').write('1')"
        design = write_design(self.work, "mutating", [sys.executable, "-c", script], {"mutating.md": "frozen\n"})
        corpus = write_corpus(self.work, [defect_entry("D1", base=self.first, head=self.first)], [])
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stderr(stderr), contextlib.redirect_stdout(stdout):
            code = replay.main(
                ["--corpus", str(corpus), "--design", str(design), "--runs", "3",
                 "--out-dir", str(self.out), "--repo", str(self.repo)]
            )
        self.assertEqual(code, 2)
        self.assertIn("design 'mutating' is not frozen", stderr.getvalue())
        self.assertEqual(counter.read_text(), "1")
        runs = json.loads((self.out / "runs.json").read_text())
        self.assertEqual([(r["run"], r["status"]) for r in runs], [(1, "failed")])
        self.assertIn("changed its frozen files during the run", runs[0]["reason"])
        self.assertIn("## Failed runs", stdout.getvalue())
        self.assertIn("changed its frozen files during the run", stdout.getvalue())
        self.assertTrue((self.out / "metrics.json").exists())

    def test_edit_on_the_last_run_stops_before_the_next_design(self):
        counter = self.work / "count"
        mutate = f"open({str(self.work / 'mutating.md')!r}, 'a').write('x'); open({str(counter)!r}, 'a').write('1')"
        other = f"open({str(counter)!r}, 'a').write('2')"
        first = write_design(self.work, "mutating", [sys.executable, "-c", mutate], {"mutating.md": "frozen\n"})
        second = write_design(self.work, "other", [sys.executable, "-c", other])
        corpus = write_corpus(self.work, [defect_entry("D1", base=self.first, head=self.first)], [])
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr), contextlib.redirect_stdout(io.StringIO()):
            code = replay.main(
                ["--corpus", str(corpus), "--design", str(first), "--design", str(second), "--runs", "1",
                 "--out-dir", str(self.out), "--repo", str(self.repo)]
            )
        self.assertEqual(code, 2)
        self.assertIn("design 'mutating' is not frozen", stderr.getvalue())
        self.assertEqual(counter.read_text(), "1")

    def test_json_written_to_out_dir(self):
        self.run_main()
        metrics = json.loads((self.out / "metrics.json").read_text())
        self.assertEqual(metrics["defects"]["D1"]["interim"]["caught"], 2)
        runs = json.loads((self.out / "runs.json").read_text())
        self.assertEqual(len(runs), 8)
        records = sorted(p.name for p in (self.out / "candidate").glob("*.json"))
        self.assertEqual(records, ["C1-run1.json", "C1-run2.json", "D1-run1.json", "D1-run2.json"])

    def test_out_dir_required_unless_plan(self):
        corpus = write_corpus(self.work, [defect_entry()], [])
        design = write_design(self.work, "interim", self.command())
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as caught:
                replay.main(["--corpus", str(corpus), "--design", str(design)])
        self.assertEqual(caught.exception.code, 2)

    def test_bad_corpus_exits_2_with_message(self):
        code, _, stderr = self.run_main(defects=[defect_entry("E05", head="abc")])
        self.assertEqual(code, 2)
        self.assertIn("corpus: defect 'E05': head must be 40 hex characters", stderr)

    def test_no_network_imports(self):
        banned = {"socket", "ssl", "http", "urllib", "ftplib", "smtplib", "xmlrpc", "requests", "asyncio", "webbrowser"}
        for name in ("replay.py",):
            tree = ast.parse((ROOT / "scripts" / name).read_text(encoding="utf-8"))
            imported = set()
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    imported.update(alias.name.split(".")[0] for alias in node.names)
                elif isinstance(node, ast.ImportFrom) and node.level == 0:
                    imported.add(node.module.split(".")[0])
                elif isinstance(node, ast.Constant) and node.value == "gh":
                    self.fail(f"{name} names the gh command")
            self.assertFalse(imported & banned, f"{name}: {imported & banned}")
            self.assertTrue(imported <= set(sys.stdlib_module_names) | {"round_comment"}, name)


if __name__ == "__main__":
    unittest.main()
