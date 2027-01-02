#!/usr/bin/env python3
"""Plan, check, and record one round of Keel review.

The review skill runs these commands, in order:

- plan: refuse what Keel does not review, count the owner's round markers,
  pick the round, its scope, and its seats, gather the problems still open,
  and write plan.json, diff.patch, and one prompt per reviewer.
- check: run the project's check, when keel.toml on the default branch names
  one, once in the head checkout, and write check.log, which every seat reads,
  and check.json. The run is a process of its own (run-check), so one call
  waits a short time only and the lead calls again while it runs.
- verify-prompt: check each reviewer's answer, number the claims, and write
  claims.json and the verifier's prompt.
- run-tests: run unittest for an agent on the round's head checkout, inside a
  macOS sandbox with no network, no home folder, and no write outside that
  agent's scratch folder; where the sandbox cannot start, run nothing.
- finish: check the verifier's verdicts, compute the result, and write
  review.json, the round as one pull request review, and replies.json, a
  reply and a thread action for each problem of the round before that has a
  thread; print the result and each defect that predates the pull request.
- link: once the review is posted, write review-body.json, its body with the
  place of each problem that has a line comment linked to it.
- set-thread: resolve or reopen the thread of one problem of the round before.
- cleanup: on every outcome, stop a check still running, remove the round's
  head worktree and then the round folder that plan marked, scratch
  root included, and nothing else; one that fails can be run again.

Everything that decides a round lives here, so the lead never computes a
result and never reads the diff or the pull request body.

Exit 0 when done, 1 when an agent answer is invalid and that agent runs again
or a test of run-tests fails, 2 when the round stops and the owner is told; a
link or set-thread that fails exits 2 too, but the review is posted by then,
so the round goes on, and a run-tests that refuses to run exits 2 to the agent
alone. Standard library only.
"""

import argparse
import contextlib
import fcntl
import hashlib
import json
import os
import pwd
import re
import shlex
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "shared"))  # the shared modules live in shared/, beside skills/

import keel_config  # noqa: E402
import ticket_sections  # noqa: E402

REVIEWERS = ("correctness", "security", "tests")
RULES_SEAT = "rules_weakening"
# The model Keel asks for in each Agent call. Session settings can run another, so a comment never shows this one.
MODELS = {"correctness": "sonnet", "security": "opus", "tests": "sonnet", RULES_SEAT: "sonnet", "verifier": "opus"}
AUTO_ROUNDS = 5  # rounds that run on their own; a later round not clean stops for the owner
MAX_DIFF_BYTES = 500_000
MAX_FILES = 150
MIN_GIT = (2, 40)  # --attr-source in shared/keel_config.py
MAX_COMMENT_CHARS = 60_000  # GitHub refuses a review or comment body over 65,536 characters
MAX_INPUT_BYTES = 2_000_000
TEMP_ROOTS = ("/tmp", "/var/tmp", "/private/var/folders")  # an agent can write anywhere in these, not only in its round folder
CHECK_TIMEOUT_MINUTES = 15  # the limit of a check whose [review] table sets no timeout_minutes
CHECK_LOG_HEAD, CHECK_LOG_TAIL = 20_000, 180_000  # bytes of the check's output the log keeps, from each end
CHECK_POLL_SECONDS = 90  # one check call waits this long, under the 2 minutes a shell call gets by default
CHECK_STOP_SECONDS = 30  # cleanup waits this long for a run it told to stop
CHECK_DRAIN_SECONDS = 5  # a run waits this long for the output of a check that has ended
CHECK_TICK_SECONDS = 0.2  # how often a wait looks again
CHECK_ENDINGS = {"passed": "passed", "failed": "failed (exit code {code})", "timed_out": "timed out after {minutes} minute{plural}",
                 "not_started": "could not start ({reason})", "stopped": "told to stop before it ended",
                 "tampered": "changed the files of the round, so the round stops",
                 "not_restored": "left a head checkout that git could not put back, so the round stops"}  # line 1 of check.log
CHECK_ENVIRONMENT = (  # the only variables of the caller that the check gets, so no credential in another one reaches its log
    "PATH",  # finds the check's program and the tools that it starts
    "HOME",  # where toolchains such as rustup, cargo and npm keep what they installed
    "TMPDIR",  # where build tools write their temporary files
)
ROUND_FOLDER = re.compile(r"tmp\.[A-Za-z0-9]+")  # the name mktemp -d gives the round's folder
CLAIM_TEXT = ("subject", "claim", "why", "fix", "text")  # the words of a claim or prior defect a round posts
HASH = re.compile(r"[0-9a-f]{40}")
CONFLICT_MARKER = re.compile(rb"^(?:<{7}|={7}|>{7})", re.MULTILINE)
CONFLICT_NOTE = (b"Note from Keel: the merge of the base had a conflict. Removed lines can be git's conflict markers and the side "
                 b"the author left out. A file whose conflict does not show that way comes again at the end, against the base "
                 b"and against the last round's head.\n\n")
MARKER = re.compile(  # base is the merge base of the base branch and head; markers written before it have none
    r"<!-- keel-review round=([1-9][0-9]*) head=([0-9a-f]{40})(?: base=([0-9a-f]{40}))? result=(clean|not_clean|stopped) -->"
)
FIELD = re.compile(r"\{([a-z_]+)\}")
CLAIM = re.compile(
    r"### C\d+\n- Seat: [a-z_]+\n- Where: (?:`(?P<where>[^`\n]+:\d+(?:-\d+)?)`|none)\n- Subject: (?P<subject>[^\n]+)\n"
    r"- Claim: (?P<claim>[^\n]+)\n- Why: (?P<why>[^\n]+)\n- Fix: (?P<fix>[^\n]+)\n- Reproduce: (?P<reproduce>[^\n]+)"
)
RANGE = re.compile(r"(.+):(\d+)-(\d+)")
MODEL_LINE = re.compile(r"Model:([^\n]*)(?:\n|\Z)")  # the first line of a reviewer's answer
MODEL_FAMILIES = ("Fable", "Haiku", "Opus", "Sonnet")  # a fixed list, so no other word can pass as a model
MODEL_NAME = re.compile(  # a display name, such as Opus 5.6, or a model id, such as claude-opus-5-6, and nothing else
    rf"(?:Claude )?(?:{'|'.join(MODEL_FAMILIES)}) [0-9]{{1,2}}(?:\.[0-9]{{1,2}})?"
    rf"|claude-(?:{'|'.join(MODEL_FAMILIES).lower()})(?:-[0-9]{{1,2}}){{1,2}}(?:-[0-9]{{8}})?")
CLAIM_ID = re.compile(r"R\d+-C\d+")
TAG = rf"<!-- keel-defect id=({CLAIM_ID.pattern}) -->"
TAG_AT_END = re.compile(TAG + r"\Z")
KIND = {"correctness": "Correctness", "security": "Security", "tests": "Test", RULES_SEAT: "Rule change"}
SEAT_OF = {kind: seat for seat, kind in KIND.items()}
KINDS = "|".join(KIND.values())
BLOCKING = "B[1-6]"  # the severities that fail a round; B2 is security and B3 is data loss
SEVERITY = re.compile(rf"{BLOCKING}|N[1-5]")  # an N severity is listed in the summary only and never fails a round
HOW = {"command": "by running:", "quote": "by quoting the file:", "rule": "by quoting a rule:"}
FIXED, STILL_OPEN = "\u2705 Fixed", "\u274c Still open"
PASSED, FAILED = "\u2705 passed", "\u274c failed"
TEST_FIRST_CURE = ("fixed without a failing test first: commit a test that fails without the fix, then the fix, "
                   "as two commits")  # a note rounds before #89 appended to a problem's text
HAND_CHECK = re.compile(r" \(needs a hand check: .*\)\Z")  # the note a cannot_run verdict appends to a problem's text
ROUND_HEADING = re.compile(r"### (?:Earlier Issues|Round \d+ (?:Issues|problems)|Problems Found)")  # "problems", "Problems Found": rounds posted before
STATUS_HEADERS = ("| # | Issue | Status |", "| # | Problem | Status |")
FOUND_HEADERS = ("| # | Severity | Kind | Where | Issue |", "| # | Kind | Where | Issue |", "| # | Kind | Where | Problem |")
CELL = r"((?:\\\||[^|\n])*?)"  # one table cell: cell() puts a backslash before every pipe
STATUS_ROW = re.compile(rf"\| (\d+) \| {CELL} \| ({FIXED}|{STILL_OPEN}) \|")
FOUND_ROW = re.compile(  # a row posted before Keel named the severity has no Severity cell
    rf"\| (\d+) \| (?:({BLOCKING}) \| )?({KINDS}) \| {CELL} \| {CELL} {TAG} \|")
FOUND_HEADER = [FOUND_HEADERS[0], "|---|---|---|---|---|"]
NOTE_HEADER = ["| Severity | Kind | Where | Issue |", "|---|---|---|---|"]
FULL_TEXT = re.compile(  # a problem with no line comment, folded or, before the fold, as one run of text
    r"(.*?) (?:<details><summary>Details</summary>)?\*\*Why:\*\* .*? \*\*Fix:\*\* .*? \*\*Proof:\*\* (.*?)(?:</details>)?")
LINE_COMMENT = re.compile(  # one posted before Keel named the severity or the kind has none; one with no reported model names none
    rf"\*\*issue \(blocking(?:, {BLOCKING})?\): "
    r"[^\n]*\*\*\n\n[^\n]*\n\n\*\*Fix:\*\* [^\n]*\n\n"
    rf"(?:\*\*Kind:\*\* (?:{KINDS})\n\n)?"
    r"<details><summary>Details</summary>\n\n\*\*Found by:\*\* [^\n]* reviewer(?: \([^\n]*\))?\n\n\*\*Proven by:\*\* [^\n]*\n\n"
    rf"((?s:.*))\n</details>\n\n{TAG}"
)
HUNK = re.compile(r"@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")
THREAD_MUTATION = "mutation($threadId: ID!) {{ {}(input: {{threadId: $threadId}}) {{ thread {{ isResolved }} }} }}"
THREAD_ACTIONS = ("resolveReviewThread", "unresolveReviewThread")
THREAD_PLACE = ("query($threadId: ID!) { node(id: $threadId) { ... on PullRequestReviewThread "
                "{ pullRequest { number repository { nameWithOwner } } } } }")
GH_TIMEOUT = 60  # seconds
TEST_NAME = re.compile(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*")  # a dotted unittest name, so never an option or a path
RUN_TESTS_FOLDER = re.compile(  # --out or --scratch with its value, in each form argparse accepts
    r""" +--(?:o|s)[a-z]*(?:=| +)(?:"[^"]*"|'[^']*'|[^\s"'])+""")
SANDBOX_EXEC = "/usr/bin/sandbox-exec"
SANDBOX_PROFILE = """\
(version 1)
(deny default)
(allow process-exec* process-fork)
(deny process-exec* (literal "/bin/launchctl") (subpath (param "TEMP")))
(allow signal (target same-sandbox))
(allow sysctl-read)
(allow file-read*)
(deny file-read* (subpath (param "HOME")))
(allow file-read-metadata)
(allow file-read* (subpath (param "GIT_DIR")))
(allow file-write* (subpath (param "SCRATCH")) (literal "/dev/null"))
(allow mach-lookup (global-name "com.apple.system.opendirectoryd.libinfo") (global-name "com.apple.bsd.dirhelper"))"""
# python3 -m unittest under -I, which drops the current folder: the folders go last, behind the standard library.
# The -- keeps a name such as discover from being read as a command of unittest.
UNITTEST = (
    "import sys, unittest; sys.path += sys.argv[1:3]; unittest.main(module=None, argv=['python3 -m unittest', '--', *sys.argv[3:]])")


class ReviewError(Exception):
    """A problem that ends a command, with its exit code: 1 runs the agent again, 2 is any other failure."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def git(repo_dir, *args, check=True):
    """Run git in repo_dir without a shell and return the CompletedProcess, stdout as bytes.

    Pathspecs are literal, so a path name is never read as a glob. A failure
    raises ReviewError(2) when check is true.
    """
    done = subprocess.run(["git", "--literal-pathspecs", *args], cwd=repo_dir, capture_output=True, check=False)
    if check and done.returncode:
        raise ReviewError(2, f"git {' '.join(args[:2])}: {done.stderr.decode(errors='replace').strip()}")
    return done


def read_text(path, code):
    """Return the UTF-8 text of the regular file path, at most MAX_INPUT_BYTES; raise ReviewError(code) otherwise.

    An agent can choose some of these paths, so a pipe or a device there never makes the read wait.
    """
    try:
        with open(path, "rb", opener=lambda name, flags: os.open(name, flags | os.O_NONBLOCK)) as file:
            if not stat.S_ISREG(os.fstat(file.fileno()).st_mode):
                raise ReviewError(code, f"{path}: not a regular file")
            data = file.read(MAX_INPUT_BYTES + 1)
    except OSError as error:
        raise ReviewError(code, f"{path}: cannot read: {error.strerror}") from error
    if len(data) > MAX_INPUT_BYTES:
        raise ReviewError(code, f"{path}: larger than {MAX_INPUT_BYTES} bytes")
    return data.decode("utf-8", errors="replace")


def read_json(path, code):
    """Return the JSON object in path; raise ReviewError(code) when it is not one."""
    try:
        value = json.loads(read_text(path, code))
    except ValueError as error:
        raise ReviewError(code, f"{path}: not JSON: {error}") from error
    if not isinstance(value, dict):
        raise ReviewError(code, f"{path}: expected a JSON object")
    return value


def write_json(path, value):
    """Write value to path as indented JSON."""
    Path(path).write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")


def read_pages(path, code):
    """Return the JSON list in path, as gh api --paginate --slurp prints it; raise ReviewError(code) otherwise."""
    try:
        value = json.loads(read_text(path, code))
    except ValueError as error:
        raise ReviewError(code, f"{path}: not JSON: {error}") from error
    if not isinstance(value, list):
        raise ReviewError(code, f"{path}: expected the pages of gh api --paginate --slurp")
    return value


def reviews_of(pages):
    """Return the reviews in the pages of GET repos/{o}/{r}/pulls/{n}/reviews; else ReviewError(2)."""
    if not isinstance(pages, list) or not all(isinstance(page, list) and all(isinstance(item, dict) for item in page)
                                              for page in pages):
        raise ReviewError(2, "reviews: expected pages that are lists of reviews")
    return [item for page in pages for item in page]


def threads_of(pages):
    """Return each review thread in the pages of threads.graphql as a flat dict; else ReviewError(2).

    A thread whose first comment has no author, or whose ids are malformed, is
    left out: it can never be one of Keel's.
    """
    if not isinstance(pages, list):
        raise ReviewError(2, "threads: expected pages of reviewThreads")
    found = []
    for page in pages:
        try:
            nodes = page["data"]["repository"]["pullRequest"]["reviewThreads"]["nodes"]
        except (KeyError, TypeError) as error:
            raise ReviewError(2, "threads: expected pages of reviewThreads") from error
        if not isinstance(nodes, list):
            raise ReviewError(2, "threads: expected pages of reviewThreads")
        for node in (item for item in nodes if isinstance(item, dict)):
            first = ((node.get("comments") or {}).get("nodes") or [None])[0]
            if not isinstance(first, dict):
                continue
            comment, line = str(first.get("fullDatabaseId")), first.get("originalLine")
            review_id = str((first.get("pullRequestReview") or {}).get("fullDatabaseId"))
            login = (first.get("author") or {}).get("login")
            if (comment.isdigit() and review_id.isdigit() and isinstance(node.get("id"), str) and isinstance(login, str)
                    and isinstance(first.get("body"), str) and isinstance(first.get("path"), str)
                    and isinstance(line, int) and isinstance(node.get("isResolved"), bool)):
                found.append({"thread": node["id"], "resolved": node["isResolved"], "comment": comment,
                              "review": review_id, "login": login, "body": first["body"]})
    return found


def counted_markers(pr, reviews, owners):
    """Return each counted round, oldest first, as a dict.

    A round is a submitted review (state COMMENTED) or, from before Keel
    posted reviews, an issue comment. It counts only when its author is an
    owner, compared without regard to case, and the first line of its body is
    the marker, so a quoted or planted marker never counts. "review" is the
    review's id, or None for an issue comment. Time O(total body length).
    """
    owners = {owner.casefold() for owner in owners}
    found = []

    def add(login, body, time, review):
        body = body if isinstance(body, str) else ""
        marker = MARKER.fullmatch(body.split("\n", 1)[0].rstrip("\r"))
        if marker and isinstance(login, str) and login.casefold() in owners:
            found.append({"round": int(marker[1]), "head": marker[2], "result": marker[4], "body": body,
                          "base": marker[3], "review": review, "time": str(time or "")})

    for comment in (item for item in pr["comments"] if isinstance(item, dict)):
        add((comment.get("author") or {}).get("login"), comment.get("body"), comment.get("createdAt"), None)
    for item in reviews:
        if item.get("state") == "COMMENTED":
            add((item.get("user") or {}).get("login"), item.get("body"), item.get("submitted_at"), str(item.get("id")))
    return sorted(found, key=lambda marker: marker["time"])


def current_series(markers, head, merge_base):
    """Return the counted rounds of the current series, or None when head is already clean.

    A clean result counts for its head and merge base only, so a later push or
    a retarget starts a new series at round 1; a marker without a base never
    matches. A stopped result does not end the series: the lead asks the owner
    before the next round. Raise ReviewError(2) when the rounds of the series
    skip or repeat a number.
    """
    if markers and markers[-1]["result"] == "clean":
        return None if markers[-1]["head"] == head and markers[-1]["base"] == merge_base else []
    cleans = [index for index, marker in enumerate(markers) if marker["result"] == "clean"]
    series = markers[cleans[-1] + 1:] if cleans else markers
    rounds = [marker["round"] for marker in series]
    if rounds != list(range(1, len(rounds) + 1)):
        raise ReviewError(2, f"counted round markers {rounds} skip or repeat a round")
    return series


def ticket_of(body):
    """Return the one ticket of this repository the body references; else ReviewError(2)."""
    refs = ticket_sections.ticket_refs(body)
    if len(refs) != 1:
        raise ReviewError(2, f"the pull request body names {len(refs)} tickets; it must name exactly one")
    repository, number = refs[0]
    if repository is not None:
        raise ReviewError(2, f"#{number} names the repository '{repository}': Keel reviews a ticket of this repository")
    return number


def refuse(config, pr, login, base):
    """Raise ReviewError(2) for a malformed pr.json, a lead that is no owner, a fork, or a base that is no full hash."""
    shape = {"number": int, "body": str, "headRefOid": str, "isCrossRepository": bool, "comments": list}
    for key, kind in shape.items():
        if not isinstance(pr.get(key), kind):
            raise ReviewError(2, f"pr.json: {key}: expected {kind.__name__}")
    if not HASH.fullmatch(pr["headRefOid"]):
        raise ReviewError(2, "pr.json: headRefOid: expected a full commit hash")
    if login.casefold() not in {owner.casefold() for owner in config["project"]["owners"]}:
        raise ReviewError(2, f"{login} is not in project.owners, so its round review would not count")
    if pr["isCrossRepository"]:
        raise ReviewError(2, "the pull request comes from a fork: the verifier runs its code here, so Keel does not review it")
    if not HASH.fullmatch(base):
        raise ReviewError(2, "--base: expected a full lowercase commit hash")


def merge_base_of(repo_dir, base, head):
    """Return the one merge base of base and head; raise ReviewError(2) for zero or several."""
    bases = git(repo_dir, "merge-base", "--all", base, head, check=False).stdout.split()
    if len(bases) != 1:
        raise ReviewError(2, f"base and head have {len(bases)} merge bases; Keel reviews a branch with exactly one")
    return bases[0].decode()


def refuse_file_count(repo_dir, base, head):
    """Raise ReviewError(2) when base...head changes no file, or more than MAX_FILES."""
    count = git(repo_dir, "diff", "-z", "--no-renames", "--ignore-submodules=none", "--name-only",
                f"{base}...{head}").stdout.count(b"\0")
    if not count:
        raise ReviewError(2, "the pull request changes nothing")
    if count > MAX_FILES:
        raise ReviewError(2, f"the pull request changes {count} files, over {MAX_FILES}: split it")


def scope_of(repo_dir, number, since, head, legacy):
    """Return "whole" for rounds 1 and 2, else "since".

    Return "whole" also when since is no ancestor of head, or when the round before was a legacy issue
    comment, whose problems are not carried forward and so get no check of their own.
    """
    if number <= 2 or legacy:
        return "whole"
    ancestor = git(repo_dir, "merge-base", "--is-ancestor", since, head, check=False).returncode == 0
    return "since" if ancestor else "whole"


def require_git(repo_dir):
    """Raise ReviewError(2) when git is older than MIN_GIT."""
    version = git(repo_dir, "version").stdout.decode(errors="replace").strip()
    found = re.match(r"git version (\d+)\.(\d+)", version)
    if not found or (int(found[1]), int(found[2])) < MIN_GIT:
        raise ReviewError(2, f"Keel review needs git {MIN_GIT[0]}.{MIN_GIT[1]} or later, and this is '{version}': update git")


def merged_tree(repo_dir, since, merge_base):
    """Return the tree git computes for a merge of merge_base into since, and the paths that conflict in it.

    A text conflict leaves its markers in the tree. The merge runs in an empty repository that only borrows the
    objects of repo_dir, with a new environment, so no .gitattributes, git configuration, or merge driver can
    solve a conflict in silence. It fetches nothing, so a clone must hold every object. A file the base adds to a
    folder the author moved stays where the base put it. Raise ReviewError(2) when git cannot merge.
    """
    objects = git(repo_dir, "rev-parse", "--path-format=absolute", "--git-path", "objects").stdout.rstrip(b"\n")
    with tempfile.TemporaryDirectory() as home:
        env = {"PATH": os.environ.get("PATH", os.defpath), "HOME": home, "GIT_CONFIG_NOSYSTEM": "1", "GIT_ATTR_NOSYSTEM": "1"}
        merge = ["-c", "merge.directoryRenames=false", "merge-tree", "--write-tree", "-z", "--no-messages", since, merge_base]
        for args, extra in ((["init", "-q", "--bare", "--template=", "--object-format=sha1", "."], {}),
                            (merge, {"GIT_DIR": home, "GIT_OBJECT_DIRECTORY": objects})):
            done = subprocess.run(["git", *args], cwd=home, env={**env, **extra}, capture_output=True, check=False)
            if done.returncode and (args is not merge or done.returncode != 1):  # 1 from merge-tree is a conflict
                raise ReviewError(2, "git cannot merge the base into the last round's head, which needs a full clone, not a "
                                     f"shallow or partial one: {done.stderr.decode(errors='replace').strip()}")
    tree, *entries = done.stdout.decode("utf-8", "surrogateescape").split("\0")
    return tree, sorted({entry.split("\t", 1)[1] for entry in entries if entry})


def since_diff(repo_dir, plan, diff):
    """Return what the author changed from the last round's head to the head, as diff(*args) prints it.

    The head is compared with the computed merge of the last round's head and the merge base, so text the base
    brought in is left out, and a merge commit that drops or changes it is not. A conflicted file that takes no
    markers (binary, or removed on one side) holds one side only in that merge, so its diffs against the base
    and against the last round's head follow, which show what the author kept of each. A conflicted file whose
    markers the head still holds follows against the base.
    """
    since, head, merge_base = plan["since"], plan["head"], plan["merge_base"]
    tree, conflicts = merged_tree(repo_dir, since, merge_base)
    if not conflicts:
        return diff(tree, head)

    def blob(revision, path):
        return git(repo_dir, "cat-file", "blob", f"{revision}:{path}", check=False).stdout

    # without renames: a conflicted file moved as it is would show as a bare rename
    data = diff("--no-renames", tree, head)
    for path in conflicts:
        marked = f"<<<<<<< {since}".encode() in blob(tree, path)
        if not marked:
            data += diff(merge_base, head, "--", path) + diff(since, head, "--", path)
        elif CONFLICT_MARKER.search(blob(head, path)):
            data += diff(merge_base, head, "--", path)
    return CONFLICT_NOTE + data if data else data


def write_diff(repo_dir, plan, out):
    """Write the diff of the round's scope to out/diff.patch; never truncate.

    Scope "whole" is base...head. Scope "since" is since_diff: what the author changed since the last round,
    without what a merge of the base brought in. No attributes file or git configuration leaves a change out.
    Raise ReviewError(2) when the diff is over MAX_DIFF_BYTES, or when it is empty in a plain round and not
    empty in a recheck, which no reviewer reads. Space O(diff size).
    """
    def diff(*args):
        return git(repo_dir, "diff", "--no-color", "--no-ext-diff", "--no-textconv", "--ignore-submodules=none", "--text",
                   *args).stdout

    data = diff(f"{plan['base']}...{plan['head']}") if plan["scope"] == "whole" else since_diff(repo_dir, plan, diff)
    if plan["recheck"] and data:
        raise ReviewError(2, f"--recheck runs no reviewers, and the commits since round {plan['round'] - 1} change "
                             f"this round's scope: run /keel:review {plan['n']} without --recheck")
    if not data and not plan["recheck"]:
        raise ReviewError(2, f"the diff of this round's scope is empty: nothing to review; to give the open problems "
                             f"a verdict, run /keel:review {plan['n']} --recheck")
    if len(data) > MAX_DIFF_BYTES:
        raise ReviewError(2, f"the diff is {len(data)} bytes, over {MAX_DIFF_BYTES}: split the pull request")
    (Path(out) / "diff.patch").write_bytes(data)


def diff_lines(repo_dir, merge_base, head):
    """Return {path: [[first, last], ...]}, the head-side lines of each hunk of merge_base..head.

    This is the pull request's diff as GitHub shows it, renames found and 3 lines of context, so a line comment
    goes only on a line it accepts: one the pull request adds, or an unchanged line in a hunk. A path git quotes is
    left out.
    """
    raw = git(repo_dir, "-c", "core.quotePath=false", "diff", "--no-color", "--no-ext-diff", "--text", "-M", "-U3",
              "--src-prefix=a/", "--dst-prefix=b/", merge_base, head).stdout.decode("utf-8", "surrogateescape")
    found, path, header = {}, None, False
    for line in raw.split("\n"):
        if line.startswith("diff --git "):
            path, header = None, True
        elif header and line.startswith("+++ "):
            path = line[6:].rstrip("\t") if line.startswith("+++ b/") else None
        elif line.startswith("@@"):
            header = False
            hunk = HUNK.match(line)
            count = int(hunk[2] or 1) if hunk else 0
            if path and count:
                found.setdefault(path, []).append([int(hunk[1]), int(hunk[1]) + count - 1])
    return found


def fill(template, values):
    """Return template with every {field} replaced in one pass, so a value is never filled again.

    Raise ReviewError(2) naming each field that has no value.
    """
    missing = sorted(set(FIELD.findall(template)) - values.keys())
    if missing:
        raise ReviewError(2, f"prompt fields without a value: {', '.join(missing)}")
    return FIELD.sub(lambda found: str(values[found[1]]), template)


def prompt_text(name):
    """Return the text of the prompt file skills/review/<name>.md, with _ in name read as -."""
    return (HERE / f"{name.replace('_', '-')}.md").read_text(encoding="utf-8")


def prompt_values(plan, out):
    """Return the fields every prompt shares, from the plan."""
    return {
        "n": plan["n"], "repo": plan["repo"], "dir": Path(out) / "head", "head": plan["head"],
        "base": plan["base"], "diff_file": Path(out) / "diff.patch", "ticket": plan["ticket"],
        "scope": plan["scope"], "since": plan["since"] or "none: round 1", "round": plan["round"],
        "check": check_rules(plan, out),
    }


def check_of(config):
    """Return the check of the config's [review] table as {"command": [...], "timeout_minutes": n}, or None with no table.

    The command is split as a shell splits words, and run with no shell. Raise ReviewError(2) when it cannot be split
    or holds no word.
    """
    table = config.get("review")
    if not table:
        return None
    if "\0" in table["check"]:
        raise ReviewError(2, "review.check: holds a NUL byte, which no command can hold")
    try:
        command = shlex.split(table["check"])
    except ValueError as error:
        raise ReviewError(2, f"review.check: cannot be read as a command: {error}") from error
    if not command:
        raise ReviewError(2, "review.check: holds no command")
    return {"command": command, "timeout_minutes": table.get("timeout_minutes", CHECK_TIMEOUT_MINUTES)}


def default_check(repo):
    """Return check_of the keel.toml that GitHub holds on the default branch of repo.

    No local file or ref is read: an agent can write in the round folder, and a fetch can move any local ref.
    """
    source = f"repos/{repo}/contents/.claude/keel.toml"
    return check_of(keel_config.loads(gh_api(source, "-H", "Accept: application/vnd.github.raw+json"), source))


def check_rules(plan, out):
    """Return the prompt section that points a seat at the check's log, or no text when the plan has no check."""
    if not plan["check"]:
        return ""
    return fill(prompt_text("check"), {"check_command": code(shlex.join(plan["check"]["command"])),
                                       "check_log": Path(out) / "check.log", "head": plan["head"]}).rstrip("\n")


def scratch_folder(plan, seat):
    """Make a new scratch folder for seat inside the round's scratch root, and return its path."""
    return tempfile.mkdtemp(prefix=f"{seat}-", dir=plan["scratch"])


def run_tests_command(out, scratch):
    """Return the run-tests command an agent starts, with the script quoted as the allowlist of a headless round names it."""
    return f'python3 "{os.path.abspath(__file__)}" run-tests --out {shlex.quote(str(out))} --scratch {shlex.quote(str(scratch))}'


def scratch_values(plan, out, seat):
    """Make the scratch folder of seat, and return the prompt fields that name it."""
    scratch = scratch_folder(plan, seat)
    return {"scratch": scratch, "run_tests": run_tests_command(out, scratch)}


def plan_round(config, pr, review_pages, thread_pages, login, base, repo, out, repo_dir, recheck=False):
    """Plan one round, write its files to out, and return the plan.

    A recheck round runs only the verifier, over the problems still open, at a
    head whose diff since the last round is empty: the head has not moved, or
    only the base was merged in, with no conflict. Return
    {"done": "clean", "head": ...} when head is already clean. Raise
    ReviewError(2) for anything Keel does not review.
    """
    refuse(config, pr, login, base)
    require_git(repo_dir)
    repo_dir = os.fsdecode(git(repo_dir, "rev-parse", "--show-toplevel").stdout.removesuffix(b"\n"))  # paths are read from the top
    head, owners = pr["headRefOid"], config["project"]["owners"]
    ticket = ticket_of(pr["body"])
    markers = counted_markers(pr, reviews_of(review_pages), owners)
    threads = threads_of(thread_pages)
    merge_base = merge_base_of(repo_dir, base, head)
    series = current_series(markers, head, merge_base)
    if series is None:
        return {"done": "clean", "head": head}
    number = len(series) + 1
    since = series[-1]["head"] if series else None
    if since == head and not recheck:
        raise ReviewError(2, f"no new commits since round {number - 1}: nothing to review; to give its open problems "
                             f"a verdict at this head, run /keel:review {pr['number']} --recheck")
    refuse_file_count(repo_dir, base, head)
    legacy = bool(series) and series[-1]["review"] is None
    prior = open_defects(series, threads, owners)
    if recheck:
        if not prior:
            raise ReviewError(2, "--recheck needs a problem still open from an earlier round, and there is none")
        if legacy or git(repo_dir, "merge-base", "--is-ancestor", since, head, check=False).returncode:
            raise ReviewError(2, f"round {number - 1} was an issue comment, or its head is no ancestor of this head: run /keel:review "
                                 f"{pr['number']} without --recheck")
        scope, seats = "since", []
    else:
        scope = scope_of(repo_dir, number, since, head, legacy)
        seats = list(REVIEWERS) + ([RULES_SEAT] if keel_config.rules_paths(repo_dir, base, head, config) else [])
    plan = {
        "round": number, "recheck": recheck, "scope": scope, "since": since, "head": head,
        "base": base, "merge_base": merge_base, "n": pr["number"], "repo": repo, "ticket": ticket, "owners": owners,
        "seats": [{"seat": seat, "model": MODELS[seat]} for seat in [*seats, "verifier"]],
        "prior_defects": prior, "markers": len(markers), "check": check_of(config),
        "next_number": last_number(markers) + 1, "anchors": diff_lines(repo_dir, merge_base, head),
    }
    write_diff(repo_dir, plan, out)
    plan["scratch"] = os.path.join(os.path.realpath(out), "scratch")
    Path(plan["scratch"]).mkdir(exist_ok=True)
    values = prompt_values(plan, out)
    shared = prompt_text("shared-rules")
    for seat in seats:
        text = fill(prompt_text(seat) + "\n" + shared, {**values, "seat": seat, "answer_file": Path(out) / f"answer-{seat}.md",
                                                           **scratch_values(plan, out, seat)})
        (Path(out) / f"prompt-{seat}.md").write_text(text, encoding="utf-8")
    write_json(Path(out) / "plan.json", plan)
    return plan


def put_file(folder, name, text):
    """Write text to a new file and move it over folder/name in one step, so what a check left at that name is never opened.

    A folder at that name is removed first. Raise ReviewError(2) when the file cannot be written, as on a full disk.
    """
    target = Path(folder) / name
    try:
        handle, part = tempfile.mkstemp(prefix="check.", dir=folder)
        with os.fdopen(handle, "w", encoding="utf-8") as file:
            file.write(text)
        if target.is_dir() and not target.is_symlink():
            remove_tree(target)
        os.replace(part, target)
    except OSError as error:
        raise ReviewError(2, f"cannot write the round's {name}: {error.strerror}") from error


def write_check(out, plan, state, output=b"", **details):
    """Write the check's log and then, in one step, its result; return the result, {"check": state}.

    The log's first lines are how the check ended, its command, and its commit; the rest is its output. The round
    folder and this script's path are taken out of every line, as unrooted does, so no seat can quote them from the log.
    Any other local path that the check prints stays.
    """
    ending = CHECK_ENDINGS[state].format(**details, plural="" if details.get("minutes") == 1 else "s")
    header = f"check: {ending}\ncommand: {shlex.join(plan['check']['command'])}\n"
    text = f"{header}commit: {plan['head']}\n\n{output.decode('utf-8', errors='replace')}"
    put_file(out, "check.log", unrooted(text, out))
    put_file(out, "check.json", json.dumps({"check": state}))
    return {"check": state}


def read_bounded(stream, kept, out):
    """Read stream to its end into kept: its first CHECK_LOG_HEAD bytes, its last CHECK_LOG_TAIL, and the count left out.

    The round folder is taken out of the bytes before they are counted, so a cut never leaves a part of its path. Bytes
    at the end of a read that may start that path, or are all of it, wait for the next read. Space
    O(CHECK_LOG_HEAD + CHECK_LOG_TAIL), however much the stream holds.
    """
    paths = [os.fsencode(os.path.join(folder, "head")) for folder in round_folders(out)]
    held = b""
    while True:
        chunk = stream.read1(65536)
        data = held + chunk
        longest = min(len(data), max(map(len, paths))) if chunk else 0
        hold = next((size for size in range(longest, 0, -1) if any(path.startswith(data[-size:]) for path in paths)), 0)
        data, held = data[:len(data) - hold], data[len(data) - hold:]
        clean = os.fsencode(unrooted(os.fsdecode(data), out))
        room = CHECK_LOG_HEAD - len(kept["head"])
        kept["head"] += clean[:room]
        kept["tail"] += clean[room:]
        extra = len(kept["tail"]) - CHECK_LOG_TAIL
        if extra > 0:
            kept["left_out"] += extra
            del kept["tail"][:extra]
        if not chunk:
            return


def fingerprint(path, before=None):
    """Return what is at path, as text that is the same only while its kind, its content, and its execute bit are.

    Anything but a file, a link, or a folder, such as a named pipe, is never opened: reading one may never end. With
    before, an earlier return value, a file of another size is named by its size alone, so a huge file that a check
    left is never read.
    """
    try:
        held = os.lstat(path)
        if stat.S_ISLNK(held.st_mode):
            return "link " + os.readlink(path)
        if stat.S_ISDIR(held.st_mode):
            return "folder"
        if not stat.S_ISREG(held.st_mode):
            return "other"
        start = f"file {bool(held.st_mode & stat.S_IXUSR)} {held.st_size} "
        if before is not None and not before.startswith(start):
            return start
        with open(path, "rb") as file:
            return start + hashlib.file_digest(file, "sha256").hexdigest()
    except OSError as error:
        return f"unreadable: {error.strerror}"


def round_files(folder, before=None):
    """Return the fingerprint of each entry of the round folder beside the check's own log, result and stop request.

    The agents and the check may change what a folder in it holds, except the head checkout's own .git file, which names
    its repository and counts as a file of the round. With before, an earlier return value, a new file is never read.
    """
    held = {entry.name: fingerprint(entry.path, None if before is None else before.get(entry.name, ""))
            for entry in os.scandir(folder) if entry.name not in ("check.log", "check.json", "check.stop")}
    held["head/.git"] = fingerprint(os.path.join(folder, "head", ".git"), before and before["head/.git"])
    return held


def tracked_files(head, commit, before=None):
    """Return the fingerprint of each file that commit tracks, and of each folder that holds one, in the checkout head.

    The bytes on disk are compared, never what git says of them: its answer depends on settings that a check can write,
    and git shows some files as modified in every checkout. With before, an earlier return value, its paths are used.
    """
    if before is None:
        listed = git(head, "--no-replace-objects", "ls-tree", "-r", "-z", "--name-only", commit).stdout
        files = [os.fsdecode(name) for name in listed.split(b"\0") if name]
        paths = {*files, *(str(folder) for name in files for folder in Path(name).parents)}
        return {path: fingerprint(os.path.join(head, path)) for path in paths}
    return {path: fingerprint(os.path.join(head, path), held) for path, held in before.items()}


def own_worktree(repo_dir, head):
    """Tell whether the .git file of the head checkout names the entry that the repository at repo_dir keeps for it.

    An agent can write that file. One that names another repository would make git run the commands of its config, and
    one that names another worktree would move that worktree. Only a plain file counts: through a link, git would follow
    a file outside the round's folder, which can change while the link stays the same.
    """
    own = os.path.join(os.path.realpath(head), ".git")
    if not os.path.isfile(own) or os.path.islink(own):
        return False
    entry = os.path.realpath(os.fsdecode(git(head, "rev-parse", "--absolute-git-dir").stdout).rstrip("\n"))
    common = git(repo_dir, "rev-parse", "--path-format=absolute", "--git-common-dir").stdout
    if os.path.dirname(entry) != os.path.join(os.path.realpath(os.fsdecode(common).rstrip("\n")), "worktrees"):
        return False
    link = os.path.join(entry, read_text(Path(entry, "gitdir"), 2).rstrip("\n"))  # git may write it relative to entry
    return os.path.join(os.path.realpath(os.path.dirname(link)), os.path.basename(link)) == own


def restore_head(head, commit, before=None):
    """Put the checkout head at commit, detached, with its tracked files as committed; tell whether it did.

    With before, what tracked_files gave when they were, the files are written again only when one differs, so a build
    made since is not stale, and they must then be the same as before. The index is built again from commit first, so a
    file that git was told to skip is restored too. Files that git does not track stay, as a build's output does. No
    git hook runs.
    """
    safe = ("--no-replace-objects", "-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false",
            "-c", "core.sparseCheckout=false")
    same = before is not None and tracked_files(head, commit, before) == before
    place = ("update-ref", "--no-deref", "HEAD", commit) if same else ("checkout", "--quiet", "--force", "--detach", commit)
    if any(git(head, *safe, *step, check=False).returncode for step in (("read-tree", commit), place)):
        return False
    return same or before is None or tracked_files(head, commit, before) == before


def check_environment():
    """Return the environment of the check: the variables of CHECK_ENVIRONMENT that are set, and no other."""
    return {name: os.environ[name] for name in CHECK_ENVIRONMENT if name in os.environ}


def run_check(out, check):
    """Run check, which default_check gave, in the head checkout, write check.log and check.json, and return {"check": state}.

    The check runs with no shell and no input, as the leader of a process group of its own. That group is killed when
    the check passes its timeout, or when cleanup asks by writing check.stop, and once the check ends too, so no
    process of the group outlives it; a process that left the group is not reached. The group is signalled only while
    the check is not yet reaped, so its id can name no other process. The check runs the pull request's code beside the
    round's prompts and plan, so a run that leaves any file of the round changed, added or gone, or the round folder with
    other permissions, ends as "tampered". The plan and the round's mark are then written again, so cleanup can still
    remove the round. Otherwise the head checkout goes back to the planned head, so the agents test the commit under
    review; a run that cannot do that ends as "not_restored". The lock files that a killed git leaves are removed first:
    none was there before the check, since the head checkout was then written. A result the check wrote is removed first,
    so the result is the run's own even when the run then fails.
    """
    plan, folder = {**read_json(Path(out) / "plan.json", 2), "check": check}, os.path.realpath(out)
    head = os.path.join(folder, "head")
    before, tracked, mode = round_files(folder), tracked_files(head, plan["head"]), os.stat(folder).st_mode
    entry = os.fsdecode(git(head, "rev-parse", "--absolute-git-dir").stdout).rstrip("\n")
    deadline = time.monotonic() + check["timeout_minutes"] * 60
    try:
        child = subprocess.Popen(check["command"], cwd=head, env=check_environment(), stdin=subprocess.DEVNULL,
                                 stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True)
    except OSError as error:
        return write_check(out, plan, "not_started", reason=error.strerror)
    kept = {"head": bytearray(), "tail": bytearray(), "left_out": 0}
    reader = threading.Thread(target=read_bounded, args=(child.stdout, kept, out), daemon=True)
    reader.start()
    state = None
    while state is None and os.waitid(os.P_PID, child.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT) is None:
        if os.path.lexists(os.path.join(folder, "check.stop")):
            state = "stopped"
        elif time.monotonic() >= deadline:
            state = "timed_out"
        else:
            time.sleep(CHECK_TICK_SECONDS)
    with contextlib.suppress(ProcessLookupError, PermissionError):  # macOS refuses a group that holds only an ended check
        os.killpg(child.pid, signal.SIGKILL)
    exit_code = child.wait()
    reader.join(CHECK_DRAIN_SECONDS)
    if not reader.is_alive():
        child.stdout.close()
    left_out = f"\n[{kept['left_out']} bytes left out]\n" if kept["left_out"] else ""
    output = bytes(kept["head"]) + left_out.encode() + bytes(kept["tail"])
    shut = os.stat(folder).st_mode != mode
    os.chmod(folder, stat.S_IMODE(mode))
    if os.path.isfile(os.path.join(folder, "check.json")):
        os.unlink(os.path.join(folder, "check.json"))
    if shut or round_files(folder, before) != before:
        state = "tampered"
        put_file(folder, "plan.json", json.dumps(plan))
        put_file(folder, "round.json", json.dumps({"round_dir": folder}))
    else:
        for name in ("index.lock", "HEAD.lock"):
            with contextlib.suppress(OSError):  # when one stays, git refuses to write the checkout
                os.unlink(os.path.join(entry, name))
        if not restore_head(head, plan["head"], tracked):
            state = "not_restored"
    return write_check(out, plan, state or ("failed" if exit_code else "passed"), output, code=exit_code,
                       minutes=check["timeout_minutes"])


def check_runs(folder):
    """Tell whether the run that holds the lock on the round folder is still alive.

    Raise ReviewError(2) when the folder is gone or cannot be read.
    """
    try:
        held = os.open(folder, os.O_RDONLY)
    except OSError as error:
        raise ReviewError(2, f"cannot read the round folder: {error.strerror}: the round stops") from error
    try:
        fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return True
    finally:
        os.close(held)
    return False


def start_check(folder, check):
    """Start the run of check as a process of its own that holds a lock on the round folder for as long as it lives.

    The lock is on the folder and not on a file in it, so a check that replaces or deletes a file cannot release it. It
    is taken before check.started is made, and the run inherits it. When another call holds it, or made the file first,
    nothing starts.
    """
    held = os.open(folder, os.O_RDONLY)
    try:
        fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
        (folder / "check.started").touch(exist_ok=False)
        subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "run-check", "--out", str(folder),
                          "--check", json.dumps(check)],
                         env=check_environment(),  # the check can read the environment of the process that runs it
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True, pass_fds=[held])
    except (BlockingIOError, FileExistsError):
        return
    finally:
        os.close(held)


def check(repo, out, repo_dir):
    """Start the project's check once, wait up to CHECK_POLL_SECONDS for its run to end, and return {"check": state}.

    The state is "none" when the plan has no check, "running" when the wait ended first, so the lead calls again, and
    otherwise how the check ended. The run is a process of its own, so it outlives this call and the time limit of the
    shell call that made it. Before the first start, the head checkout must be a real folder at the planned head;
    otherwise this raises ReviewError(2) and nothing runs. The command and its timeout come from the default branch of
    repo on GitHub, never from the round folder, where an agent can write: a plan that holds another check raises too,
    and so does, once there is a check to run, a repo_dir inside a temp folder, where an agent could have made a
    repository, or a head checkout whose .git file names anything but its own worktree of repo_dir. Every tracked file
    is then written once, so a sparse repository gets a whole checkout. A result is read only once the run has ended, so
    one the check wrote itself is replaced by the run's own. Raise ReviewError(2) when the check changed the files of
    the round, when its run was told to stop, which only the check itself or a cleanup does, or when its run ended with
    no result, since nothing then compared those files. This is no sandbox: the check runs as the same user, so one that
    kills its own run, or leaves a process outside its group, can still write these files.
    """
    plan = read_json(Path(out) / "plan.json", 2)
    folder = Path(os.path.abspath(out))
    result, head = folder / "check.json", folder / "head"
    if not any(os.path.lexists(folder / name) for name in ("check.started", "check.json")):
        current = default_check(repo)
        if plan.get("check") != current:
            raise ReviewError(2, "the plan's check is not the one keel.toml names on the default branch: the round stops")
        if not current:
            return {"check": "none"}
        if in_temp_folder(repo_dir):
            raise ReviewError(2, "the check never runs from a repository inside a temp folder: run it from the project's checkout")
        if head.is_symlink() or not head.is_dir():
            raise ReviewError(2, "the head checkout is missing: add it before the check runs")
        if not own_worktree(repo_dir, head):
            raise ReviewError(2, "the head checkout is not this repository's own worktree: the round stops")
        if git(head, "rev-parse", "HEAD").stdout.decode().strip() != plan["head"]:
            raise ReviewError(2, "the head checkout is not at the planned head, so its check would judge another commit")
        if not restore_head(head, plan["head"]):
            raise ReviewError(2, "git cannot write the head checkout's tracked files: the round stops")
        start_check(folder, current)
    waited = time.monotonic() + CHECK_POLL_SECONDS
    while check_runs(folder):
        if time.monotonic() >= waited:
            return {"check": "running"}
        time.sleep(CHECK_TICK_SECONDS)
    if not result.is_file():
        raise ReviewError(2, "the check's run ended without a result, so nothing compared the round's files: the round stops")
    state = read_json(result, 2)
    if state["check"] == "tampered":
        raise ReviewError(2, "the check changed the files of the round, so no agent can trust its prompt: the round stops")
    if state["check"] == "not_restored":
        raise ReviewError(2, "git could not put the head checkout back after the check, so the agents would test other files: "
                             "the round stops")
    if state["check"] == "stopped":
        raise ReviewError(2, "the check was told to stop before it ended, so its log is no result: the round stops")
    return state


def stop_check(folder):
    """Tell a check still running in the round folder to stop, and wait up to CHECK_STOP_SECONDS for its run to end.

    The folder is opened to this user first, since the check may have shut it.
    """
    if os.path.isdir(folder) and not os.access(folder, os.R_OK | os.W_OK | os.X_OK):
        try:
            os.chmod(folder, 0o700)
        except OSError as error:
            raise ReviewError(2, f"cannot open the round folder: {error.strerror}") from error
    if not check_runs(folder):
        return
    Path(folder, "check.stop").touch()
    waited = time.monotonic() + CHECK_STOP_SECONDS
    while check_runs(folder) and time.monotonic() < waited:
        time.sleep(CHECK_TICK_SECONDS)


def mark_round(out):
    """Write out/round.json, which records out as a round folder that cleanup may remove."""
    write_json(Path(out) / "round.json", {"round_dir": os.path.realpath(out)})


def user_temp_folder():
    """Return the per-user temp folder that mktemp uses on macOS when TMPDIR is unset, or None elsewhere."""
    if sys.platform != "darwin":
        return None
    done = subprocess.run(["getconf", "DARWIN_USER_TEMP_DIR"], capture_output=True, text=True, check=False)
    return done.stdout.strip() if done.returncode == 0 and done.stdout.strip() else None


def temp_folders():
    """Return the real path of each folder in which mktemp -d makes a round folder."""
    return {os.path.realpath(path) for path in (tempfile.gettempdir(), user_temp_folder()) if path}


def in_temp_folder(path):
    """Tell whether path is a temp folder or lies in one: TEMP_ROOTS, and those in which mktemp -d makes a round folder.

    Folders are compared by identity: on macOS one folder can have several real paths, by letter case or by volume.
    """
    real = Path(os.path.realpath(path))
    roots = [root for root in (*TEMP_ROOTS, *temp_folders()) if os.path.isdir(root)]
    return any(os.path.samefile(folder, root) for folder in (real, *real.parents) for root in roots)


def temp_round(out, action):
    """Return the resolved folder out; raise ReviewError(2), which says that action is refused, unless it has a round folder's place and name."""
    folder = os.path.realpath(out)
    if os.path.dirname(folder) not in temp_folders() or not ROUND_FOLDER.fullmatch(os.path.basename(folder)):
        raise ReviewError(2, f"refusing to {action} {escaped(folder)}: not a mktemp -d folder of a temp folder")
    return folder


def round_folder(out, action):
    """Return the resolved round folder out; raise ReviewError(2), which says that action is refused, when it is not one.

    It must be a ROUND_FOLDER right inside a system temp folder and, when it
    exists, hold the round.json that mark_round wrote for it.
    """
    folder = temp_round(out, action)
    if not os.path.lexists(folder):
        return folder
    try:
        marked = read_json(Path(folder) / "round.json", 2) == {"round_dir": folder}
    except ReviewError:
        marked = False
    if not marked:
        raise ReviewError(2, f"refusing to {action} {escaped(folder)}: plan did not mark it as a round folder")
    return folder


def git_folder(head, action):
    """Return the git folder of the repository that head is a worktree of; raise ReviewError(2) naming action when it is none.

    An agent can change head/.git to name any folder, and tests may read the
    folder returned here, so that folder must name head as its worktree in
    return: outside the temp folders, only git writes that.
    """
    link = os.path.join(head, ".git")
    entry = os.path.realpath(os.path.join(head, read_text(link, 2).removeprefix("gitdir: ").strip()))
    if (os.path.basename(os.path.dirname(entry)) != "worktrees"
            or os.path.realpath(os.path.join(entry, read_text(os.path.join(entry, "gitdir"), 2).strip())) != link):
        raise ReviewError(2, f"refusing to {action} {escaped(head)}: no repository lists this head as its worktree")
    return os.path.dirname(os.path.dirname(entry))


def run_tests(out, scratch, names):
    """Run unittest on names, or on the whole suite, in the round's head checkout; return 0, or 1 when a test fails.

    The tests run inside SANDBOX_PROFILE with a new environment, and import
    modules of the checkout and of scratch, a folder inside the round's scratch
    root. Raise ReviewError(2), with no test run, when the sandbox or a folder
    is not what it must be, and ReviewError(1) when unittest ends in another
    way: a test can choose that exit code, so it never means that none ran.
    """
    if sys.platform != "darwin":
        raise ReviewError(2, "refusing to run tests: their sandbox exists only on macOS")
    if not os.path.isfile(SANDBOX_EXEC):
        raise ReviewError(2, f"refusing to run tests: {SANDBOX_EXEC} is missing")
    for name in names:
        if not TEST_NAME.fullmatch(name):
            raise ReviewError(2, f"refusing to run {name}: not a dotted test name")
    folder = round_folder(out, "run tests in")
    head, scratch = os.path.join(folder, "head"), os.path.realpath(scratch)
    if os.path.islink(head) or not os.path.isdir(head):
        raise ReviewError(2, f"refusing to run tests in {escaped(folder)}: it has no head checkout")
    if Path(folder, "scratch") not in Path(scratch).parents or not os.path.isdir(scratch):
        raise ReviewError(2, f"refusing to run tests with {escaped(scratch)}: not a scratch folder of this round")
    folders = {"HOME": os.path.realpath(pwd.getpwuid(os.getuid()).pw_dir), "GIT_DIR": git_folder(head, "run tests in"),
               "TEMP": os.path.dirname(folder), "SCRATCH": scratch}
    parameters = [word for key, value in folders.items() for word in ("-D", f"{key}={value}")]
    # git's own folder goes first: /usr/bin/git is a launcher that cannot write its cache in the sandbox, so each call is slow
    path = git(head, "--exec-path").stdout.decode().strip() + os.pathsep + os.environ.get("PATH", os.defpath)
    env = {"PATH": path, "HOME": scratch, "TMPDIR": scratch, "PYTHONDONTWRITEBYTECODE": "1"}
    python = [SANDBOX_EXEC, "-p", SANDBOX_PROFILE, *parameters, sys.executable, "-I", "-B", "-c"]
    trial = subprocess.run([*python, ""], cwd=head, env=env, stdin=subprocess.DEVNULL, capture_output=True, check=False)
    if trial.returncode:
        reason = escaped(trial.stderr.decode(errors="replace").strip())
        raise ReviewError(2, f"refusing to run tests: Python does not start in the sandbox (exit {trial.returncode}): {reason}")
    done = subprocess.run([*python, UNITTEST, head, scratch, *names], cwd=head, env=env, stdin=subprocess.DEVNULL, check=False)
    if done.returncode not in (0, 1):
        raise ReviewError(1, f"unittest found no test, or a test ended the run early (exit {done.returncode})")
    return done.returncode


def worktree_block(repo_dir, path):
    """Return the lines git lists for the worktree at path, or None when it lists none there."""
    listed = git(repo_dir, "worktree", "list", "--porcelain").stdout.decode(errors="replace")
    for block in listed.split("\n\n"):
        lines = block.strip("\n").split("\n")
        if lines[0].startswith("worktree ") and os.path.realpath(lines[0][len("worktree "):]) == path:
            return lines
    return None


def has_entry(held, name):
    """Tell whether the folder open as held has an entry that the disk finds by name, a broken link included."""
    try:
        os.lstat(name, dir_fd=held)
    except FileNotFoundError:
        return False
    return True


def remove_worktree(repo_dir, folder, held, head):
    """Remove the worktree at head in the round folder, open as held; return "removed", or "missing" when git lists none.

    A worktree there that is not the round's own raises ReviewError(2) and
    nothing is removed: one not detached at head, any when head is None, a
    locked one, and a checkout whose .git names another worktree. Other
    worktrees are left as they are, with no prune. The files go before git
    drops the worktree, and .git goes last of them, so git lists the rest of a
    removal that failed or was stopped, and a later cleanup finishes it.
    """
    path = os.path.join(folder, "head")
    lines = worktree_block(repo_dir, path)
    if lines is None:
        return "missing"
    if head is None or f"HEAD {head}" not in lines or "detached" not in lines:
        raise ReviewError(2, f"refusing to remove {path}: it is not detached at the planned head")
    if any(line.split(" ")[0] == "locked" for line in lines):
        raise ReviewError(2, f"refusing to remove {path}: it is locked")
    try:
        if has_entry(held, "head"):
            remove_checkout(repo_dir, path, held)
    except OSError as error:
        raise ReviewError(2, f"{path}: cannot remove: {error}") from error
    done = git(repo_dir, "worktree", "remove", "--force", path, check=False)
    if done.returncode and worktree_block(repo_dir, path) is not None:
        raise ReviewError(2, f"git worktree remove: {done.stderr.decode(errors='replace').strip()}")
    return "removed"


def remove_checkout(repo_dir, path, held):
    """Remove the head checkout at path, in the folder open as held; raise ReviewError(2) when its .git is not the round's.

    A checkout without .git is what a stopped removal leaves. One whose permissions keep this user out is opened first.
    """
    if not os.access("head", os.R_OK | os.W_OK | os.X_OK, dir_fd=held):
        with contextlib.suppress(OSError, NotImplementedError, ValueError):  # the removal then fails, and says why
            open_folder("head", held)
    link = os.path.join(path, ".git")
    if os.path.lexists(link):
        own = git(repo_dir, "rev-parse", "--path-format=absolute", "--git-common-dir").stdout.decode().rstrip("\n")
        if not os.path.isfile(link) or git_folder(path, "remove") != os.path.realpath(own):
            raise ReviewError(2, f"refusing to remove {path}: its .git does not name this worktree")
    head = os.open("head", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=held)
    try:
        remove_entries(head, path, ".git")
    finally:
        os.close(head)
    os.rmdir("head", dir_fd=held)


def open_folder(name, dir_fd=None):
    """Give this user every permission on the folder name of dir_fd; leave a link, or anything but a folder, as it is.

    The change never follows a link, so a folder swapped for one after the look costs its target nothing.
    """
    mode = os.lstat(name, dir_fd=dir_fd).st_mode
    if stat.S_ISDIR(mode):
        os.chmod(name, stat.S_IMODE(mode) | stat.S_IRWXU, dir_fd=dir_fd, follow_symlinks=False)


def remove_tree(path, dir_fd=None):
    """Remove the folder path with shutil.rmtree, which never follows a symlink; raise ReviewError(2) when it cannot.

    With dir_fd, its parent folder held open, only the last name of path is looked up, in that folder.
    When a first try fails, this opens the folder and each folder in it to this user, from the top down, and tries once
    more. File flags, such as uchg of macOS, stay as they are, so an entry with one is not removed.
    """
    name = path if dir_fd is None else os.path.basename(path)
    try:
        try:
            shutil.rmtree(name, dir_fd=dir_fd)
        except OSError:
            open_folder(name, dir_fd)
            for _, folders, _, held in os.fwalk(name, follow_symlinks=False, dir_fd=dir_fd):
                for folder in folders:  # fwalk enters them only after this loop
                    open_folder(folder, held)
            shutil.rmtree(name, dir_fd=dir_fd)
    except (OSError, NotImplementedError, ValueError) as error:  # chmod raises the last two where it cannot but follow a link
        raise ReviewError(2, f"{path}: cannot remove: {error}") from error


def remove_entries(held, path, last):
    """Remove each entry of the folder open as held, whatever its path names by then; the entry named last goes last."""
    for entry in sorted(os.scandir(held), key=lambda entry: entry.name == last):
        if entry.is_dir(follow_symlinks=False):
            remove_tree(os.path.join(path, entry.name), held)
        else:
            os.unlink(entry.name, dir_fd=held)


def remove_round(folder, held):
    """Remove the round folder, open as held; raise ReviewError(2) when it cannot, with the round's mark still there.

    The mark goes last. When the empty folder then cannot go, the mark is written again.
    """
    try:
        remove_entries(held, folder, "round.json")
        try:
            os.rmdir(folder)
        except OSError:
            with open("round.json", "x", encoding="utf-8", opener=lambda name, flags: os.open(name, flags, 0o600, dir_fd=held)) as mark:
                json.dump({"round_dir": folder}, mark)
            raise
    except OSError as error:
        raise ReviewError(2, f"{folder}: cannot remove: {error}") from error


def cleanup(out, repo_dir):
    """Stop a check still running, remove the round's head worktree and then its folder; return what each step did.

    A folder that round_folder refuses raises ReviewError(2) and nothing is
    removed. A head that is a symlink is refused, and a worktree there must be
    detached at the head plan.json records. When the worktree cannot go, only
    the scratch root inside the folder is removed. A cleanup that fails can be
    repeated.
    """
    folder = temp_round(out, "clean up")
    if not os.path.lexists(folder):
        return {"worktree": "missing", "folder": "missing"}
    stop_check(folder)  # before the mark is read: a check may have removed it, and the run that ends writes it again
    round_folder(out, "clean up")
    if not shutil.rmtree.avoids_symlink_attacks:
        raise ReviewError(2, "refusing to clean up: shutil.rmtree may follow a symlink on this platform")
    head = os.path.join(folder, "head")
    if os.path.islink(head):
        raise ReviewError(2, f"refusing to clean up {escaped(folder)}: {head} is a symlink")
    plan_file = Path(folder) / "plan.json"
    planned = read_json(plan_file, 2).get("head") if plan_file.is_file() else None
    try:
        held = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError as error:
        raise ReviewError(2, f"{folder}: cannot open: {error.strerror}") from error
    try:
        try:
            worktree = remove_worktree(repo_dir, folder, held, planned)
            if worktree == "missing" and has_entry(held, "head"):
                raise ReviewError(2, f"kept {folder}: {head} is not a worktree that git lists here")
        except ReviewError:
            with contextlib.suppress(FileNotFoundError):
                if stat.S_ISDIR(os.lstat("scratch", dir_fd=held).st_mode):
                    remove_tree(os.path.join(folder, "scratch"), held)
            raise
        remove_round(folder, held)
    finally:
        os.close(held)
    return {"worktree": worktree, "folder": "removed"}


def model_name(value):
    """Return value when it is a plain model name, else None: an agent that read hostile text wrote it."""
    return value if isinstance(value, str) and MODEL_NAME.fullmatch(value) else None


def parse_answer(seat, text):
    """Return the claims of one reviewer's answer; raise ReviewError(1) naming the seat when malformed.

    A valid answer is a line with the model the reviewer runs on, then exactly
    "No claims." or one or more claim blocks. An answer with no model line, or
    with no plain model name on it, is valid too: its claims have no model. The
    seat comes from the answer's file, never from its Seat line.
    """
    text = text.strip()
    line = MODEL_LINE.match(text)
    model = model_name(line[1].strip(" ")) if line else None
    text = text[line.end():].strip() if line else text
    if text == "No claims.":
        return []
    blocks = re.split(r"\n\s*(?=### C)", text)
    found = [CLAIM.fullmatch(block.strip()) for block in blocks]
    if not text or not all(found):
        raise ReviewError(1, f"answer-{seat}.md: malformed answer: run the {seat} seat again")
    return [{"seat": seat, "model": model, **{key: claim[key] for key in ("where", "subject", "claim", "why", "fix", "reproduce")}}
            for claim in found]


def verify_prompt(out, repo_dir):
    """Number every reviewer claim, write claims.json and prompt-verifier.md, and return the claim count."""
    plan = read_json(Path(out) / "plan.json", 2)
    claims = []
    for seat in (entry["seat"] for entry in plan["seats"] if entry["seat"] != "verifier"):
        for claim in parse_answer(seat, read_text(Path(out) / f"answer-{seat}.md", 1)):
            claims.append({"id": f"R{plan['round']}-C{len(claims) + 1}", **claim})
    commits = []
    if plan["since"]:  # a since commit lost to a force-push lists no commits
        listed = git(repo_dir, "rev-list", "--reverse", f"{plan['since']}..{plan['head']}", check=False)
        commits = listed.stdout.decode().split() if listed.returncode == 0 else []
    write_json(Path(out) / "claims.json", {"round": plan["round"], "claims": claims,
                                           "prior_defects": plan["prior_defects"], "commits": commits})
    values = {**prompt_values(plan, out), "claims_file": Path(out) / "claims.json", "answer_file": Path(out) / "verdicts.json",
              **scratch_values(plan, out, "verifier")}
    (Path(out) / "prompt-verifier.md").write_text(fill(prompt_text("verifier"), values), encoding="utf-8")
    return len(claims)


def text_ok(value):
    """Tell whether value is a string with some text."""
    return isinstance(value, str) and bool(value.strip())


def verdict_problem(item, claim, prior, targets):
    """Return why one verdict is invalid, or None when it is valid.

    prior tells whether claim is a prior defect, which needs no severity: it was posted as blocking. targets are
    the ids a duplicate can name: the proven ones that are the pull request's own, so no duplicate hides a problem
    behind a defect that is not posted.
    """
    if item.get("verdict") == "cannot_run" and not prior:
        return "cannot_run is for a prior defect only"
    if item.get("verdict") == "duplicate":
        if prior:
            return "duplicate is for a claim of this round only"
        return None if text_ok(item.get("of")) and item["of"] in targets else \
            "duplicate needs of, the id of a proven claim that is owned, or of a proven prior defect"
    if item.get("verdict") in ("not_proven", "cannot_run"):
        return None if text_ok(item.get("reason")) else f"{item['verdict']} needs a reason"
    if item.get("verdict") != "proven":
        return "verdict must be proven, not_proven, duplicate, or cannot_run"
    proof = item.get("proof")
    kind = proof.get("kind") if isinstance(proof, dict) else None
    fields = {"command": ("command",), "quote": ("source", "text"), "rule": ("source", "text")}.get(kind) \
        if isinstance(kind, str) else None
    if not fields or set(proof) != {"kind", *fields} or not all(text_ok(proof[field]) for field in fields):
        return "proven needs proof: a command, or a quote or rule with source and text"
    if not isinstance(item.get("owned"), bool) or not text_ok(item.get("text")):
        return "proven needs owned and text"
    line = item.get("line")
    has_place = text_ok(item.get("file")) and isinstance(line, int) and not isinstance(line, bool) and line > 0
    if not has_place and (claim.get("where") or "file" in item or "line" in item):
        return "proven needs file and line"
    if not prior and not (text_ok(item.get("severity")) and SEVERITY.fullmatch(item["severity"])):
        return "proven needs severity: B1 to B6, or N1 to N5"
    return None


def blocks(item):
    """Tell whether the severity of a new proven defect fails the round."""
    return re.fullmatch(BLOCKING, item["severity"]) is not None


def check_verdicts(verdicts, expected, prior_ids):
    """Return the verdicts when every expected id has exactly one valid verdict; else ReviewError(1)."""
    items = verdicts.get("claims")
    if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
        raise ReviewError(1, "verdicts.json: claims: expected a list of objects")
    counts = Counter(item.get("id") if isinstance(item.get("id"), str) else "" for item in items)
    wrong = sorted(set(expected) ^ set(counts)) + sorted(id_ for id_, count in counts.items() if count > 1)
    if wrong:
        named = [id_ for id_ in wrong if CLAIM_ID.fullmatch(id_)]
        unnamed = f"{len(wrong) - len(named)} malformed" if len(named) < len(wrong) else ""
        listed = " and ".join(part for part in (", ".join(named), unnamed) if part)
        raise ReviewError(1, f"verdicts.json: ids missing, extra, or repeated: {listed}")
    targets = {item["id"] for item in items
               if item.get("verdict") == "proven" and (item.get("owned") is True or item["id"] in prior_ids)}
    for item in items:
        problem = verdict_problem(item, expected[item["id"]], item["id"] in prior_ids, targets)
        if problem:
            raise ReviewError(1, f"verdicts.json: {item['id']}: {problem}")
    return items


def finish(out):
    """Check the verdicts and the pull request now, write review.json and replies.json, and return what to print.

    That is the result, and each proven defect that predates the pull request: it is never posted, so the owner
    can open a ticket for it. A stopped result adds "stopped", the line that tells the owner the next round is
    theirs to decide. A prior defect proven again counts as owned whatever its verdict says: it was posted
    as this pull request's, and stays open until a round marks it fixed. A prior defect whose proof cannot run
    stays open too, for the owner to check by hand. A new defect with an N severity never fails the round.
    """
    plan = read_json(Path(out) / "plan.json", 2)
    claims = read_json(Path(out) / "claims.json", 2)
    now = read_json(Path(out) / "pr-now.json", 2)
    if now.get("headRefOid") != plan["head"]:
        raise ReviewError(2, "the head moved since plan: post nothing and start the round again")
    reviews = reviews_of(read_pages(Path(out) / "reviews-now.json", 2))
    if not isinstance(now.get("comments"), list) or len(counted_markers(now, reviews, plan["owners"])) != plan["markers"]:
        raise ReviewError(2, "a round appeared since plan: post nothing")
    threads = {item["thread"]: item for item in threads_of(read_pages(Path(out) / "threads-now.json", 2))}
    expected = {claim["id"]: {key: unrooted(value, out) if key in CLAIM_TEXT and isinstance(value, str) else value
                              for key, value in claim.items()} for claim in claims["claims"] + plan["prior_defects"]}
    prior_ids = {prior["id"] for prior in plan["prior_defects"]}
    verdicts = read_json(Path(out) / "verdicts.json", 1)
    items = check_verdicts(verdicts, expected, prior_ids)
    proven = [{**item, "proof": scrubbed(item["proof"], out), "owned": item["owned"] or item["id"] in prior_ids}
              for item in items if item["verdict"] == "proven"]
    held = {item["id"]: unrooted(item["reason"], out) for item in items if item["verdict"] == "cannot_run"}
    blocking = [item for item in proven if item["owned"] and (item["id"] in prior_ids or blocks(item))]
    result = "clean" if not blocking and not held else "stopped" if plan["round"] >= AUTO_ROUNDS else "not_clean"
    review, replies = render(plan, result, proven, expected, threads, held, verdicts.get("model"))
    for text in [review["body"], *(item["body"] for item in review["comments"]), *(reply for reply, _, _ in replies)]:
        if len(text) > MAX_COMMENT_CHARS:
            kind = "review body" if text is review["body"] else "line comment or reply"
            raise ReviewError(2, f"a {kind} is {len(text)} characters, over {MAX_COMMENT_CHARS}")
    write_json(Path(out) / "review.json", review)
    index = []
    for number, (reply, thread, action) in enumerate(replies, 1):
        write_json(Path(out) / f"reply-{number}.json", {"body": reply})
        if action:
            write_json(Path(out) / f"thread-{number}.json",
                       {"query": THREAD_MUTATION.format(action), "variables": {"threadId": thread["thread"]}})
        index.append({"comment": thread["comment"], "reply": f"reply-{number}.json",
                      "thread": f"thread-{number}.json" if action else None})
    write_json(Path(out) / "replies.json", {"replies": index})
    shown = {"result": result, "pre_existing": [
        {"id": item["id"], "where": f"{item['file']}:{item['line']}" if "file" in item else None,
         "text": item["text"], "proof": item["proof"]} for item in proven if not item["owned"]]}
    if result == "stopped":
        shown["stopped"] = f"round {plan['round']} was not clean: the owner decides whether round {plan['round'] + 1} runs"
    return shown


def comment_url(plan, comment_id):
    """Return the address of one line comment of the plan's pull request."""
    return f"https://github.com/{plan['repo']}/pull/{plan['n']}#discussion_r{comment_id}"


def link(out, comments_file):
    """Write review-body.json, the body of review.json with the Where of each problem that has a line comment linked to it.

    comments_file holds the posted review's comments, as gh api --paginate --slurp lists them. A comment counts by
    the tag Keel ends it with, and its link is built from the plan and the comment's id, never read from GitHub.
    Return the number of rows linked.
    """
    plan = read_json(Path(out) / "plan.json", 2)
    body = read_json(Path(out) / "review.json", 2)["body"]
    pages = read_pages(comments_file, 2)
    if not all(isinstance(page, list) and all(
            isinstance(item, dict) and type(item.get("id")) is int and isinstance(item.get("body"), str) for item in page)
               for page in pages):
        raise ReviewError(2, f"{comments_file}: expected pages of comments, each with an id and a body")
    count = 0
    for item in (item for page in pages for item in page):
        tag = TAG_AT_END.search(item["body"])
        if tag:
            url = comment_url(plan, item["id"])
            row = re.compile(rf"^(\| \d+ \| {BLOCKING} \| (?:{KINDS}) \| )(`[^\n]*?`)( \| {CELL} <!-- keel-defect id={tag[1]} --> \|)$",
                             re.M)
            body, linked = row.subn(lambda found: f"{found[1]}[{found[2]}]({url}){found[3]}", body)
            count += linked
    if len(body) > MAX_COMMENT_CHARS:
        raise ReviewError(2, f"the review body is {len(body)} characters, over {MAX_COMMENT_CHARS}")
    write_json(Path(out) / "review-body.json", {"body": body})
    return count


def gh_api(path, *args, request=None):
    """Run gh api on path with args, request as JSON on its input, and return the bytes it prints; ReviewError(2) when gh fails."""
    try:
        done = subprocess.run(["gh", "api", path, *args], input=json.dumps(request).encode() if request else None,
                              capture_output=True, check=False, timeout=GH_TIMEOUT)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise ReviewError(2, f"gh api {path}: {error}") from error
    if done.returncode:
        raise ReviewError(2, f"gh api {path}: {done.stderr.decode(errors='replace').strip()}")
    return done.stdout


def gh_graphql(request):
    """Send request to GitHub's GraphQL API and return the bytes gh prints."""
    return gh_api("graphql", "--input", "-", request=request)


def set_thread(repo, number, out, name):
    """Send the request of the file name in out, one finish wrote, to GitHub, and return its thread id.

    The request must be exactly the resolve or the reopen mutation for the thread of one of the plan's prior defects,
    so this command sends no other mutation, whatever the file holds. An agent can write in out, so the plan is not
    trusted for where the thread is: GitHub must place it on pull request number of repo. ReviewError(2) when either
    check fails, or when gh does.
    """
    request = read_json(Path(out) / name, 2)
    plan = Path(out) / "plan.json"
    try:
        threads = [prior["thread"] for prior in read_json(plan, 2)["prior_defects"] if prior["thread"]]
    except (LookupError, TypeError) as error:
        raise ReviewError(2, f"{plan}: cannot read the threads of the earlier problems") from error
    if request not in [{"query": THREAD_MUTATION.format(action), "variables": {"threadId": thread}}
                       for action in THREAD_ACTIONS for thread in threads]:
        raise ReviewError(2, f"{name}: not a request to resolve or reopen a thread of this round")
    thread = request["variables"]["threadId"]
    answer = gh_graphql({"query": THREAD_PLACE, "variables": {"threadId": thread}})
    try:
        node = json.loads(answer)["data"]["node"]
    except (ValueError, LookupError, TypeError) as error:
        raise ReviewError(2, f"{thread}: cannot read the answer of gh about its pull request") from error
    if node != {"pullRequest": {"number": number, "repository": {"nameWithOwner": repo}}}:
        raise ReviewError(2, f"{thread}: not a thread of {repo} {number}")
    gh_graphql(request)
    return thread


def one_line(value):
    """Return value with every line break, and the space around it, as one space."""
    return re.sub(r"\s*[\r\n]+\s*", " ", str(value)).strip()


def inline(value):
    """Return free text as one line of Markdown that renders as plain text, mentions no one, and links nothing.

    A code span, a run of backticks closed by a run of the same length, is kept as it is: GitHub forms no mention,
    reference, or link inside one. Elsewhere Markdown punctuation, ~ and & included, is escaped, so no character
    reference such as &#64; forms a character, and a zero-width space
    goes after every @ and #, after the colon of ://, after www, after the GH of GH-<digits>, and after the first
    character of a run of 7 to 40 hex digits, which GitHub would read as a commit. A pipe is left for cell() to
    escape.
    """
    parts = re.split(r"((?<!`)(`+)(?!`).*?(?<!`)\2(?!`))", one_line(value))
    kept = []
    for index, part in enumerate(parts):
        if index % 3 == 2:
            continue  # the backtick run that re.split also returns
        if index % 3 == 1:
            kept.append(part)
            continue
        text = re.sub(r"([\\`*_\[\]<>~&])", r"\\\1", part)
        text = re.sub(r"(www)(?=\.)", "\\1\u200b", text.replace("@", "@\u200b").replace("#", "#\u200b"), flags=re.I)
        text = re.sub(r"(?<![0-9A-Za-z])(GH)(?=-\d)", "\\1\u200b", text, flags=re.I)
        text = re.sub(r"(?<![0-9A-Za-z])([0-9a-f])(?=[0-9a-f]{6,39}(?![0-9A-Za-z]))", "\\1\u200b", text, flags=re.I)
        kept.append(text.replace("://", ":\u200b//"))
    return "".join(kept)


def code(value):
    """Return value as one Markdown code span, whatever backticks it holds."""
    value = one_line(value)
    fence = "`" * (max((len(run) for run in re.findall(r"`+", value)), default=0) + 1)
    pad = " " if value.startswith("`") or value.endswith("`") else ""
    return f"{fence}{pad}{value}{pad}{fence}"


def fenced(value):
    """Return value as a fenced code block, its fence longer than any run of backticks in it."""
    fence = "`" * max(3, max((len(run) for run in re.findall(r"`+", value)), default=0) + 1)
    return f"{fence}\n{value}\n{fence}"


def sentence(value):
    """Return value ending in one full stop."""
    value = value.strip()
    return value if value.endswith((".", "!", "?")) else value + "."


def cell(value):
    """Return value as one line of a Markdown table cell: no line break, and no bare pipe."""
    return one_line(value).replace("|", "\\|")


def round_folders(out):
    """Return the round folder as given and as resolved, longest first, so neither is replaced inside the other."""
    return sorted({str(Path(out)), os.path.realpath(out)}, key=len, reverse=True)


def unrooted(text, out):
    """Return text with the round folder replaced in both its forms: its head checkout by ., the rest by <tmp>.

    A run-tests command becomes python3 -m unittest, which a reader can run in a checkout of the head.
    Any other mention of this script keeps only its file name.
    """
    script = os.path.abspath(__file__)
    text = re.sub(rf"python3 +([\"']?){re.escape(script)}\1 +run-tests([^`\n|;&]*)",
                  lambda found: "python3 -m unittest" + RUN_TESTS_FOLDER.sub("", found[2]), text)
    text = text.replace(script, os.path.basename(script))
    for folder in round_folders(out):
        text = text.replace(os.path.join(folder, "head"), ".").replace(folder, "<tmp>")
    return text


def scrubbed(proof, out):
    """Return proof without the round folder: a leading cd into the checkout goes, and any other mention is replaced."""

    def clean(text):
        for folder in round_folders(out):
            text = text.removeprefix(f"cd {os.path.join(folder, 'head')} && ")
        return unrooted(text, out)

    return {key: value if key == "kind" else clean(value) for key, value in proof.items()}


def proof_text(proof):
    """Return the proof of one problem as one line of Markdown."""
    if proof["kind"] == "command":
        return f"{code(proof['command'])} fails at head."
    return f"{code(proof['source'])} reads {code(proof['text'])}."


def proof_block(proof):
    """Return the proof of one problem for its line comment: the command, or the place and the quoted line."""
    if proof["kind"] == "command":
        return fenced(proof["command"])
    return f"{code(proof['source'])}\n\n{fenced(proof['text'])}"


def place(item, claim, anchors):
    """Return the first and last line of a new problem's line comment, or None when it can be no line comment.

    The first line is the verdict's, and must be in a hunk of the pull request's diff. The last is the end of the
    range the reviewer named from that same line, when that hunk holds every line up to it; otherwise the first line
    again.
    """
    if "file" not in item:
        return None
    first = item["line"]
    named = RANGE.fullmatch(claim.get("where") or "")
    last = int(named[3]) if named and named[1] == item["file"] and int(named[2]) == first else first
    for begin, end in anchors.get(item["file"], []):
        if begin <= first <= end:
            return first, last if first < last <= end else first
    return None


def with_model(agent, value):
    """Return agent with the model it reported in parentheses, or alone when value is no plain model name."""
    name = model_name(value)
    return f"{agent} ({inline(name)})" if name else agent


def line_comment(item, claim, spot, checker_model):
    """Return the line comment of one new problem on spot, its first and last line.

    It holds the severity, the subject, why it matters, the fix, the kind of the reviewer that raised it, who found
    and who proved it with the model each one reported, the proof, and the hidden tag, in the order ticket #43 lists them.
    Ticket #83 added the severity.
    """
    seat, (first, last) = claim["seat"], spot
    body = (f"**issue (blocking, {item['severity']}): {inline(claim['subject'])}**\n\n{inline(sentence(claim['why']))}\n\n"
            f"**Fix:** {inline(sentence(claim['fix']))}\n\n**Kind:** {KIND[seat]}\n\n"
            f"<details><summary>Details</summary>\n\n**Found by:** "
            f"{with_model(seat.replace('_', '-') + ' reviewer', claim.get('model'))}\n\n"
            f"**Proven by:** {with_model('checker', checker_model)}, {HOW[item['proof']['kind']]}\n\n"
            f"{proof_block(item['proof'])}\n</details>\n\n"
            f"<!-- keel-defect id={item['id']} -->")
    comment = {"path": item["file"], "line": last, "side": "RIGHT", "body": body}
    if last > first:
        comment.update(start_line=first, start_side="RIGHT")
    return comment


def issue_cells(item, claim, details):
    """Return the Severity, Kind, Where, and Issue cells of one new problem's summary row.

    The problem is its subject, one line. With details, for one with no line comment to say the rest, why it matters,
    the fix, and the proof are folded under it.
    """
    where = cell(code(f"{item['file']}:{item['line']}")) if "file" in item else "none"
    text = inline(claim["subject"])
    if details:
        text += (f" <details><summary>Details</summary>**Why:** {inline(sentence(claim['why']))} "
                 f"**Fix:** {inline(sentence(claim['fix']))} **Proof:** {proof_text(item['proof'])}</details>")
    return f"{item['severity']} | {KIND[claim['seat']]} | {where} | {cell(text)}"


def note_sections(notes, expected):
    """Yield the Non-blocking section for notes, the most complete first, down to the empty text.

    First every row has its details, then none has, then rows go from the end, with a line that counts them.
    """
    for kept in range(len(notes), 0, -1):
        for details in (True, False) if kept == len(notes) else (False,):
            rows = [f"| {issue_cells(item, expected[item['id']], details)} |" for item in notes[:kept]]
            left = [f"Left out, to keep the review short enough to post: {len(notes) - kept} more.", ""] if kept < len(notes) else []
            yield "\n".join(["### Non-blocking", "", *NOTE_HEADER, *rows, "", *left, ""])
    yield ""


def status_text(prior, reason):
    """Return a prior defect's Earlier Issues text, with the hand check note when reason, why its proof cannot run.

    A note an earlier round appended is taken off first, so it is never doubled and goes once the defect is fixed.
    """
    text = HAND_CHECK.sub("", prior["text"].removesuffix(f" ({TEST_FIRST_CURE})"))
    return f"{text} ({cell(f'needs a hand check: {inline(reason)}')})" if reason else text


def render(plan, result, proven, expected, threads, held, checker_model):
    """Return review.json and the (reply, thread, action) of each prior problem whose thread is still there.

    A prior problem is still open when the verifier proved it again, or when held maps its id to why its proof
    cannot run; otherwise it is fixed. The summary lists each with its status. A new owned problem that blocks is a
    numbered row of the summary, numbers going on from plan's next_number, and a line comment too when its line is in a
    hunk of the pull request's diff. One that does not block is a row of the Non-blocking table only, with no number,
    tag, or line comment, so it opens no thread and no later round reads it; that table is the first of note_sections()
    that leaves the body short enough to post with the links that link() adds. A defect that predates the pull request is
    not posted. expected maps each id to its claim or prior defect; threads maps each thread id to the thread now.
    checker_model is the model the verifier reported.
    """
    open_now = {item["id"]: item for item in proven}
    prior_ids = {prior["id"] for prior in plan["prior_defects"]}
    replies = []
    for prior in plan["prior_defects"]:
        thread = threads.get(prior["thread"])
        if thread is None:
            continue
        if prior["id"] in open_now or prior["id"] in held:
            text = (f"{STILL_OPEN}.\n\n**Proof:** {proof_text(open_now[prior['id']]['proof'])}" if prior["id"] in open_now
                    else f"{STILL_OPEN}: the proof cannot run at head, so the owner checks it by hand.\n\n"
                         f"**Why:** {inline(sentence(held[prior['id']]))}")
            replies.append((text, thread, "unresolveReviewThread" if thread["resolved"] else None))
        else:
            replies.append((f"{FIXED} in `{plan['head'][:7]}`.", thread, None if thread["resolved"] else "resolveReviewThread"))
    new = [item for item in proven if item["owned"] and item["id"] not in prior_ids]
    found, comments = [], []
    for number, item in enumerate(filter(blocks, new), plan["next_number"]):
        claim = expected[item["id"]]
        spot = place(item, claim, plan["anchors"])
        if spot:
            comments.append(line_comment(item, claim, spot, checker_model))
        found.append(f"| {number} | {issue_cells(item, claim, not spot)} <!-- keel-defect id={item['id']} --> |")
    status = [f"| {prior['number']} | {status_text(prior, held.get(prior['id']))} | "
              f"{STILL_OPEN if prior['id'] in open_now or prior['id'] in held else FIXED} |"
              for prior in plan["prior_defects"]]
    notes = [item for item in new if not blocks(item)]
    head = "\n".join([
        f"<!-- keel-review round={plan['round']} head={plan['head']} base={plan['merge_base']} result={result} -->",
        f"## Keel review - round {plan['round']}: {PASSED if result == 'clean' else FAILED}",
        "",
        *(["### Earlier Issues", "", STATUS_HEADERS[0], "|---|---|---|", *status, ""]
          if status else []),
        *([f"### Round {plan['round']} Issues", "", *FOUND_HEADER, *found, ""] if found else []),
        "",
    ])
    links = len(comments) * len(f"[]({comment_url(plan, '0' * 20)})")  # room for link(): no comment id has over 20 digits
    for section_text in note_sections(notes, expected):
        body = f"{head}{section_text}Commit reviewed: {plan['head']}\n"
        if len(body) + links <= MAX_COMMENT_CHARS:
            break
    review = {"commit_id": plan["head"], "event": "COMMENT", "body": body, "comments": comments}
    return review, replies


def unwrap(where):
    """Return the text of one Where cell, a code span from code() or a link around one, unescaping a cell's pipes.

    A cell that is neither is returned as it is.
    """
    linked = re.fullmatch(r"\[(.*)\]\([^()\s]*\)", where)
    where = linked[1] if linked else where
    found = re.fullmatch(r"(`+) ?(.*?) ?\1", where.replace("\\|", "|"))
    return found[2] if found else where


def section(lines, headers):
    """Return the lines under the first round heading whose table has one of headers, up to the next heading.

    The status table sits under "### Earlier Issues" and the new issues under "### Round <n> Issues"; older rounds used
    other headings, so the table's header row tells them apart.
    """
    for start in (index for index, line in enumerate(lines) if ROUND_HEADING.fullmatch(line)):
        found = []
        for line in lines[start + 1:]:
            if line.startswith(("#", "Commit reviewed:")):
                break
            found.append(line)
        if any(line in headers for line in found):
            return found
        if any(line.startswith("|") for line in found) and not any(line in STATUS_HEADERS + FOUND_HEADERS for line in found):
            raise ReviewError(2, "Keel cannot read a table of a round's review: the owner decides")
    return []


def rows(lines, pattern, number):
    """Return the fullmatch of pattern for each data row of a table; raise ReviewError(2) for a row it cannot read."""
    found = []
    for line in lines:
        if line.startswith("|") and not line.startswith(("| # |", "|---")):
            row = pattern.fullmatch(line)
            if not row:
                raise ReviewError(2, f"Keel cannot read a problem row of round {number}'s review: the owner decides")
            found.append(row)
    return found


def found_rows(marker):
    """Return the rows of the table of a counted round's own new issues."""
    lines = [line.rstrip("\r") for line in marker["body"].split("\n")]
    return rows(section(lines, FOUND_HEADERS), FOUND_ROW, marker["round"])


def last_number(markers):
    """Return the highest problem number any counted round review lists, or 0, so numbers run on across series."""
    return max((int(row[1]) for marker in markers if marker["review"] is not None for row in found_rows(marker)),
               default=0)


def open_defects(series, threads, owners):
    """Return the problems still open after the last round of the series, oldest first, as plan.json holds them.

    Walk the rounds in order: a problem the round's Earlier Issues table marks fixed is dropped; the rows of the
    round's own issues table are added, each with its number, severity (None in a round posted before severities), kind,
    place, and text. Its proof comes from its line comment, or, with none, from the row's own full text; a row whose
    line comment is gone has no proof. A line comment counts only on the first comment of a thread, by an owner, on a counted round's review, in Keel's exact
    form, so a tag written anywhere else is never a problem. A line comment with no row raises ReviewError(2). A round posted as an
    issue comment, before Keel posted reviews, counts toward the round number only.
    """
    owners = {owner.casefold() for owner in owners}
    by_review = {}
    for thread in threads:
        found = LINE_COMMENT.fullmatch(thread["body"].replace("\r\n", "\n"))
        if found and thread["login"].casefold() in owners:
            by_review.setdefault(thread["review"], {})[found[2]] = {
                "proof": found[1], "comment": thread["comment"], "thread": thread["thread"]}
    still = {}
    for marker in (item for item in series if item["review"] is not None):
        lines = [line.rstrip("\r") for line in marker["body"].split("\n")]
        ids = {defect["number"]: id_ for id_, defect in still.items()}
        for row in rows(section(lines, STATUS_HEADERS), STATUS_ROW, marker["round"]):
            if row[3] == FIXED:
                still.pop(ids.get(int(row[1])), None)
            elif ids.get(int(row[1])) in still:
                still[ids[int(row[1])]]["text"] = row[2]  # the latest round's words for a problem still open
        placed, listed = by_review.get(marker["review"], {}), set()
        for row in found_rows(marker):
            number, (severity, kind, where, text, id_) = int(row[1]), row.groups()[1:]
            listed.add(id_)
            defect = {"id": id_, "number": number, "severity": severity, "seat": SEAT_OF[kind],
                      "where": None if where == "none" else unwrap(where), "text": text, "proof": None,
                      "comment": None, "thread": None}
            full = FULL_TEXT.fullmatch(text)
            if id_ in placed:
                defect.update(placed[id_])
            elif full:
                defect.update(text=full[1], proof=full[2])
            still[id_] = defect
        if placed.keys() - listed:
            raise ReviewError(2, f"Keel cannot read a line comment of round {marker['round']}'s review, "
                                 "which has no row in its summary: the owner decides")
    return list(still.values())


def escaped(text):
    """Return text with each character that is not printable as its backslash escape.

    A stop message can carry a path name the pull request chose, and the lead shows that message to the owner, so a
    line break, a terminal escape, or a lone surrogate in it must never start a line of its own or reach the lead raw.
    """
    return "".join(char if char.isprintable() else char.encode("unicode_escape").decode("ascii") for char in text)


def main(argv=None):
    """Run one command; return the process exit code."""
    parser = argparse.ArgumentParser(prog="review.py", description="Plan, check, and record one round of Keel review.")
    commands = parser.add_subparsers(dest="command", required=True)
    plan = commands.add_parser("plan", help="plan the round and write its prompts")
    for flag, text in (("--config", "the default branch's keel.toml"), ("--pr", "gh pr view --json output"),
                       ("--reviews", "gh api --paginate --slurp output of the pull request's reviews"),
                       ("--threads", "gh api graphql --paginate --slurp output of threads.graphql"),
                       ("--login", "the lead's GitHub login"), ("--base", "full hash of origin/<baseRefName>"),
                       ("--repo", "owner/name of the repository"), ("--out", "the round's folder")):
        plan.add_argument(flag, required=True, help=text)
    plan.add_argument("--recheck", action="store_true",
                      help="run only the verifier over the problems still open, when the scope diff is empty")
    for name, text in (("check", "run the project's check once in the head checkout, and wait for its result"),
                       ("run-check", "the check's own run, which check starts: never run it by hand"),
                       ("verify-prompt", "check the answers and write the verifier's prompt"),
                       ("run-tests", "run unittest on the round's head checkout inside a sandbox"),
                       ("finish", "check the verdicts and write review.json and replies.json"),
                       ("link", "link each problem of the posted review that has a line comment to it"),
                       ("set-thread", "resolve or reopen the thread of one problem of the round before"),
                       ("cleanup", "remove the round's worktree and folder, on any outcome")):
        commands.add_parser(name, help=text).add_argument("--out", required=True, help="the round's folder")
    commands.choices["check"].add_argument("repo", help="owner/name of the repository whose default branch names the check")
    commands.choices["run-check"].add_argument("--check", required=True, help="the check to run, as JSON")
    commands.choices["run-tests"].add_argument("--scratch", required=True, help="the agent's scratch folder in the round")
    commands.choices["run-tests"].add_argument("names", nargs="*",
                                               help="dotted names of tests in the checkout or in --scratch; none runs the whole suite")
    commands.choices["link"].add_argument("--comments", required=True,
                                          help="gh api --paginate --slurp output of the posted review's comments")
    commands.choices["set-thread"].add_argument("repo", help="owner/name of the repository")
    commands.choices["set-thread"].add_argument("number", type=int, help="the pull request the thread must be on")
    commands.choices["set-thread"].add_argument("--thread", required=True,
                                                help="the name of a thread file of replies.json")
    args = parser.parse_args(argv)
    try:
        if args.command == "plan":
            mark_round(args.out)
            config = keel_config.load_file(args.config)
            planned = plan_round(config, read_json(args.pr, 2), read_pages(args.reviews, 2),
                                 read_pages(args.threads, 2), args.login, args.base, args.repo, args.out, Path.cwd(),
                                 args.recheck)
            shown = {key: planned[key] for key in ("done", "round", "recheck", "scope", "head", "seats") if key in planned}
        elif args.command == "check":
            shown = check(args.repo, args.out, Path.cwd())
        elif args.command == "run-check":
            shown = run_check(args.out, json.loads(args.check))
        elif args.command == "verify-prompt":
            shown = {"claims": verify_prompt(args.out, Path.cwd())}
        elif args.command == "run-tests":
            return run_tests(args.out, args.scratch, args.names)
        elif args.command == "finish":
            shown = finish(args.out)
        elif args.command == "set-thread":
            shown = {"thread": set_thread(args.repo, args.number, args.out, args.thread)}
        elif args.command == "cleanup":
            shown = cleanup(args.out, Path.cwd())
        else:
            shown = {"links": link(args.out, args.comments)}
    except (keel_config.ConfigError, keel_config.ChangeError, ReviewError) as error:
        print(escaped(str(error)), file=sys.stderr)
        return getattr(error, "code", 2)
    print(json.dumps(shown, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
