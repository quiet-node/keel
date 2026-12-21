#!/usr/bin/env python3
"""Plan, check, and record one round of Keel review.

The review skill runs five commands, in order:

- plan: refuse what Keel does not review, count the owner's round markers,
  pick the round, its scope, and its seats, gather the problems still open,
  and write plan.json, diff.patch, and one prompt per reviewer.
- verify-prompt: check each reviewer's answer, number the claims, and write
  claims.json and the verifier's prompt.
- finish: check the verifier's verdicts, compute the result, and write
  review.json, the round as one pull request review, and replies.json, a
  reply and a thread action for each problem of the round before that has a
  thread; print the result and each defect that predates the pull request.
- link: once the review is posted, write review-body.json, its body with each
  problem's place linked to its line comment.
- cleanup: on every outcome, remove the round's head worktree with git and
  the scratch root that plan made and recorded, and nothing else.

Everything that decides a round lives here, so the lead never computes a
result and never reads the diff or the pull request body.

Exit 0 when done, 1 when an agent answer is invalid and that agent runs again,
2 when the round stops and the owner is told. Standard library only.
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "shared"))  # the shared modules live in shared/, beside skills/

import keel_config  # noqa: E402
import ticket_sections  # noqa: E402

REVIEWERS = ("correctness", "security", "tests")
RULES_SEAT = "rules_weakening"
MODELS = {"correctness": "sonnet", "security": "opus", "tests": "sonnet", RULES_SEAT: "sonnet", "verifier": "opus"}
AUTO_ROUNDS = 5  # rounds that run on their own; a later round not clean stops for the owner
MAX_DIFF_BYTES = 300_000
MAX_FILES = 150
MAX_COMMENT_CHARS = 60_000  # GitHub refuses a review or comment body over 65,536 characters
MAX_INPUT_BYTES = 2_000_000
SCRATCH_PREFIX = "keel-review-"  # the round's scratch root is a folder of the system temp folder with this prefix
ROUND_FOLDER = re.compile(r"tmp\.[A-Za-z0-9]+")  # the name mktemp -d gives the round's folder
HASH = re.compile(r"[0-9a-f]{40}")
MARKER = re.compile(  # base is the merge base of the base branch and head; markers written before it have none
    r"<!-- keel-review round=([1-9][0-9]*) head=([0-9a-f]{40})(?: base=([0-9a-f]{40}))? result=(clean|not_clean|stopped) -->"
)
FIELD = re.compile(r"\{([a-z_]+)\}")
CLAIM = re.compile(
    r"### C\d+\n- Seat: [a-z_]+\n- Where: (?:`(?P<where>[^`\n]+:\d+(?:-\d+)?)`|none)\n- Subject: (?P<subject>[^\n]+)\n"
    r"- Claim: (?P<claim>[^\n]+)\n- Why: (?P<why>[^\n]+)\n- Fix: (?P<fix>[^\n]+)\n- Reproduce: (?P<reproduce>[^\n]+)"
)
RANGE = re.compile(r"(.+):(\d+)-(\d+)")
CLAIM_ID = re.compile(r"R\d+-C\d+")
TAG = rf"<!-- keel-defect id=({CLAIM_ID.pattern}) -->"
TAG_AT_END = re.compile(TAG + r"\Z")
KIND = {"correctness": "Correctness", "security": "Security", "tests": "Test", RULES_SEAT: "Rule change"}
SEAT_OF = {kind: seat for seat, kind in KIND.items()}
KINDS = "|".join(KIND.values())
HOW = {"command": "by running:", "quote": "by quoting the file:", "rule": "by quoting a rule:"}
FIXED, STILL_OPEN = "\u2705 Fixed", "\u274c Still open"
PASSED, FAILED = "\u2705 passed", "\u274c failed"
NO_TEST_FIRST = "fixed without a failing test first"  # the verifier's text for a fix with no failing test before it
TEST_FIRST_CURE = f"{NO_TEST_FIRST}: commit a test that fails without the fix, then the fix, as two commits"
ROUND_HEADING = re.compile(r"### (?:Earlier Issues|Round \d+ (?:Issues|problems)|Problems Found)")  # "problems", "Problems Found": rounds posted before
STATUS_HEADERS = ("| # | Issue | Status |", "| # | Problem | Status |")
FOUND_HEADERS = ("| # | Kind | Where | Issue |", "| # | Kind | Where | Problem |")
CELL = r"((?:\\\||[^|\n])*?)"  # one table cell: cell() puts a backslash before every pipe
STATUS_ROW = re.compile(rf"\| (\d+) \| {CELL} \| ({FIXED}|{STILL_OPEN}) \|")
FOUND_ROW = re.compile(rf"\| (\d+) \| ({KINDS}) \| {CELL} \| {CELL} {TAG} \|")
FOUND_HEADER = [FOUND_HEADERS[0], "|---|---|---|---|"]
FULL_TEXT = re.compile(  # a problem with no line comment, folded or, before the fold, as one run of text
    r"(.*?) (?:<details><summary>Details</summary>)?\*\*Why:\*\* .*? \*\*Fix:\*\* .*? \*\*Proof:\*\* (.*?)(?:</details>)?")
LINE_COMMENT = re.compile(  # a line comment posted before Keel named the kind has no Kind line
    r"\*\*issue \(blocking\): [^\n]*\*\*\n\n[^\n]*\n\n\*\*Fix:\*\* [^\n]*\n\n"
    rf"(?:\*\*Kind:\*\* (?:{KINDS})\n\n)?"
    r"<details><summary>Details</summary>\n\n\*\*Found by:\*\* [^\n]* reviewer \([^\n]*\)\n\n\*\*Proven by:\*\* [^\n]*\n\n"
    rf"((?s:.*))\n</details>\n\n{TAG}"
)
HUNK = re.compile(r"@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")
THREAD_MUTATION = "mutation($threadId: ID!) {{ {}(input: {{threadId: $threadId}}) {{ thread {{ isResolved }} }} }}"


class ReviewError(Exception):
    """A problem that ends a command, with its exit code: 1 runs the agent again, 2 stops the round."""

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
    """Return the UTF-8 text of path, at most MAX_INPUT_BYTES; raise ReviewError(code) otherwise."""
    try:
        data = Path(path).read_bytes()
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


def diff_paths(repo_dir, base, head):
    """Return the paths base...head changes, read NUL-separated."""
    raw = git(repo_dir, "-c", "core.quotePath=false", "diff", "-z", "--no-renames", "--name-only", f"{base}...{head}")
    return [path for path in raw.stdout.decode("utf-8", "surrogateescape").split("\0") if path]


def changed_paths(repo_dir, base, head):
    """Return the paths base...head changes.

    Raise ReviewError(2) for no change, or more than MAX_FILES paths.
    """
    paths = diff_paths(repo_dir, base, head)
    if not paths:
        raise ReviewError(2, "the pull request changes nothing")
    if len(paths) > MAX_FILES:
        raise ReviewError(2, f"the pull request changes {len(paths)} files, over {MAX_FILES}: split it")
    return paths


def scope_of(repo_dir, number, since, head, legacy):
    """Return "whole" for rounds 1 and 2, else "since".

    Return "whole" also when since is no ancestor of head, or when the round before was a legacy issue
    comment, whose problems are not carried forward and so get no check of their own.
    """
    if number <= 2 or legacy:
        return "whole"
    ancestor = git(repo_dir, "merge-base", "--is-ancestor", since, head, check=False).returncode == 0
    return "since" if ancestor else "whole"


def write_diff(repo_dir, plan, paths, out):
    """Write the diff of the round's scope to out/diff.patch; never truncate.

    Scope "since" diffs since..head only on the paths of base...head and
    base...since, so default-branch commits merged in are left out and a fix
    that removes a file, or reverts it to base, stays in. Raise ReviewError(2) when
    the diff is empty or over MAX_DIFF_BYTES. Space O(diff size).
    """
    if plan["scope"] == "whole":
        args = [f"{plan['base']}...{plan['head']}"]
    else:
        listed = sorted({*paths, *diff_paths(repo_dir, plan["base"], plan["since"])})
        args = [plan["since"], plan["head"], "--", *listed]
    data = git(repo_dir, "diff", "--no-color", "--no-ext-diff", "--text", *args).stdout
    if not data:
        raise ReviewError(2, "the diff of this round's scope is empty: nothing to review")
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
        "scratch": plan["scratch"],
    }


def plan_round(config, pr, review_pages, thread_pages, login, base, repo, out, repo_dir):
    """Plan one round, write its files to out, and return the plan.

    Return {"done": "clean", "head": ...} when head is already clean. Raise
    ReviewError(2) for anything Keel does not review.
    """
    refuse(config, pr, login, base)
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
    if since == head:
        raise ReviewError(2, f"no new commits since round {number - 1}: nothing to review")
    paths = changed_paths(repo_dir, base, head)
    seats = list(REVIEWERS) + ([RULES_SEAT] if keel_config.rules_paths(repo_dir, base, head, config) else [])
    plan = {
        "round": number, "scope": scope_of(repo_dir, number, since, head, bool(series) and series[-1]["review"] is None), "since": since, "head": head,
        "base": base, "merge_base": merge_base, "n": pr["number"], "repo": repo, "ticket": ticket, "owners": owners,
        "seats": [{"seat": seat, "model": MODELS[seat]} for seat in [*seats, "verifier"]],
        "prior_defects": open_defects(series, threads, owners), "markers": len(markers),
        "next_number": last_number(markers) + 1, "anchors": diff_lines(repo_dir, merge_base, head),
    }
    write_diff(repo_dir, plan, paths, out)
    plan_file = Path(out) / "plan.json"
    if plan_file.is_file() and "scratch" in (earlier := read_json(plan_file, 2)):
        remove_scratch(earlier["scratch"])
    plan["round_dir"] = os.path.realpath(out)
    plan["scratch"] = os.path.realpath(tempfile.mkdtemp(prefix=SCRATCH_PREFIX))
    try:
        values = prompt_values(plan, out)
        shared = prompt_text("shared-rules")
        for seat in seats:
            text = fill(prompt_text(seat) + "\n" + shared, {**values, "seat": seat, "answer_file": Path(out) / f"answer-{seat}.md"})
            (Path(out) / f"prompt-{seat}.md").write_text(text, encoding="utf-8")
        write_json(plan_file, plan)
    except BaseException:
        os.rmdir(plan["scratch"])
        raise
    return plan


def remove_worktree(repo_dir, path, head):
    """Remove the git worktree at path with git; return "removed", or "missing" when git lists none there.

    A worktree there that is not detached at head is not the round's own, so it
    raises ReviewError(2) and nothing is removed. Other worktrees are left as
    they are, with no prune.
    """
    target = os.path.realpath(path)
    listed = git(repo_dir, "worktree", "list", "--porcelain").stdout.decode(errors="replace")
    for block in listed.split("\n\n"):
        lines = block.strip("\n").split("\n")
        if lines[0].startswith("worktree ") and os.path.realpath(lines[0][len("worktree "):]) == target:
            if f"HEAD {head}" not in lines or "detached" not in lines:
                raise ReviewError(2, f"refusing to remove {target}: it is not detached at the planned head {head}")
            git(repo_dir, "worktree", "remove", "--force", target)
            return "removed"
    return "missing"


def scratch_root(recorded):
    """Return recorded when it is a scratch root that plan made; raise ReviewError(2) otherwise.

    The recorded path must be its own resolved path, with no symlink in it, and
    a SCRATCH_PREFIX folder right inside the system temp folder. shutil.rmtree
    removes a symlink inside the root without following it, and refuses a root
    that is a symlink; a platform where it cannot do so safely is refused too.
    """
    parent = os.path.realpath(tempfile.gettempdir())
    if not (isinstance(recorded, str) and os.path.isabs(recorded) and os.path.realpath(recorded) == recorded
            and os.path.dirname(recorded) == parent and os.path.basename(recorded).startswith(SCRATCH_PREFIX)):
        raise ReviewError(2, f"refusing to remove {escaped(repr(recorded))}: not a {SCRATCH_PREFIX} folder of {parent}")
    if not shutil.rmtree.avoids_symlink_attacks:
        raise ReviewError(2, "refusing to remove the scratch root: shutil.rmtree may follow a symlink on this platform")
    return recorded


def remove_tree(path):
    """Remove the folder path with shutil.rmtree; raise ReviewError(2) when it cannot."""
    try:
        shutil.rmtree(path)
    except OSError as error:
        raise ReviewError(2, f"{path}: cannot remove: {error}") from error


def remove_scratch(recorded):
    """Remove the scratch root recorded, after scratch_root accepts it, and return what happened."""
    root = scratch_root(recorded)
    if not os.path.lexists(root):
        return f"missing: nothing to remove at {root}"
    remove_tree(root)
    return "removed"


def cleanup(out, repo_dir):
    """Remove the round's head worktree, its scratch root and its folder, on any outcome; return what each step did.

    The folder must be a ROUND_FOLDER right inside the system temp folder, and
    its plan.json must record that folder as round_dir and a scratch root;
    otherwise this raises ReviewError(2) and removes nothing. The scratch root
    is removed even when the worktree step fails, and the folder only once
    nothing is left at its head path.
    """
    folder, parent = os.path.realpath(out), os.path.realpath(tempfile.gettempdir())
    if os.path.dirname(folder) != parent or not ROUND_FOLDER.fullmatch(os.path.basename(folder)):
        raise ReviewError(2, f"refusing to clean up {escaped(folder)}: not a mktemp -d folder of {parent}")
    if not os.path.lexists(folder):
        return {"worktree": "missing", "scratch": "missing", "folder": "missing"}
    plan_file = Path(folder) / "plan.json"
    plan = read_json(plan_file, 2) if plan_file.is_file() else {}
    if plan.get("round_dir") != folder or "scratch" not in plan or not isinstance(plan.get("head"), str):
        raise ReviewError(2, f"refusing to clean up {escaped(folder)}: its plan.json does not record this round")
    scratch_root(plan["scratch"])
    head = Path(folder) / "head"
    try:
        worktree = remove_worktree(repo_dir, head, plan["head"])
    except ReviewError:
        remove_scratch(plan["scratch"])
        raise
    shown = {"worktree": worktree, "scratch": remove_scratch(plan["scratch"])}
    if os.path.lexists(head):
        raise ReviewError(2, f"kept {folder}: {head} is not a worktree that git lists here")
    remove_tree(folder)
    return {**shown, "folder": "removed"}


def parse_answer(seat, text):
    """Return the claims of one reviewer's answer; raise ReviewError(1) naming the seat when malformed.

    A valid answer is exactly "No claims." or one or more claim blocks. The
    seat comes from the answer's file, never from its Seat line.
    """
    text = text.strip()
    if text == "No claims.":
        return []
    blocks = re.split(r"\n\s*(?=### C)", text)
    found = [CLAIM.fullmatch(block.strip()) for block in blocks]
    if not text or not all(found):
        raise ReviewError(1, f"answer-{seat}.md: malformed answer: run the {seat} seat again")
    return [{"seat": seat, **{key: claim[key] for key in ("where", "subject", "claim", "why", "fix", "reproduce")}}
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
    values = {**prompt_values(plan, out), "claims_file": Path(out) / "claims.json", "answer_file": Path(out) / "verdicts.json"}
    (Path(out) / "prompt-verifier.md").write_text(fill(prompt_text("verifier"), values), encoding="utf-8")
    return len(claims)


def text_ok(value):
    """Tell whether value is a string with some text."""
    return isinstance(value, str) and bool(value.strip())


def verdict_problem(item, claim):
    """Return why one verdict is invalid, or None when it is valid."""
    if item.get("verdict") == "not_proven":
        return None if text_ok(item.get("reason")) else "not_proven needs a reason"
    if item.get("verdict") != "proven":
        return "verdict must be proven or not_proven"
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
    return None


def check_verdicts(verdicts, expected):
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
    for item in items:
        problem = verdict_problem(item, expected[item["id"]])
        if problem:
            raise ReviewError(1, f"verdicts.json: {item['id']}: {problem}")
    return items


def finish(out):
    """Check the verdicts and the pull request now, write review.json and replies.json, and return what to print.

    That is the result, and each proven defect that predates the pull request: it is never posted, so the owner
    can open a ticket for it. A stopped result adds "stopped", the line that tells the owner the next round is
    theirs to decide. A prior defect proven again counts as owned whatever its verdict says: it was posted
    as this pull request's, and stays open until a round marks it fixed.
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
    expected = {claim["id"]: claim for claim in claims["claims"] + plan["prior_defects"]}
    items = check_verdicts(read_json(Path(out) / "verdicts.json", 1), expected)
    prior_ids = {prior["id"] for prior in plan["prior_defects"]}
    proven = [{**item, "proof": scrubbed(item["proof"], out), "owned": item["owned"] or item["id"] in prior_ids}
              for item in items if item["verdict"] == "proven"]
    defects = [item for item in proven if item["owned"]]
    result = "clean" if not defects else "stopped" if plan["round"] >= AUTO_ROUNDS else "not_clean"
    review, replies = render(plan, result, proven, expected, threads)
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


def link(out, comments_file):
    """Write review-body.json, the body of review.json with each problem's Where linked to its line comment.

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
            url = f"https://github.com/{plan['repo']}/pull/{plan['n']}#discussion_r{item['id']}"
            row = re.compile(rf"^(\| \d+ \| (?:{KINDS}) \| )(`[^\n]*?`)( \| {CELL} <!-- keel-defect id={tag[1]} --> \|)$",
                             re.M)
            body, linked = row.subn(lambda found: f"{found[1]}[{found[2]}]({url}){found[3]}", body)
            count += linked
    if len(body) > MAX_COMMENT_CHARS:
        raise ReviewError(2, f"the review body is {len(body)} characters, over {MAX_COMMENT_CHARS}")
    write_json(Path(out) / "review-body.json", {"body": body})
    return count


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


def scrubbed(proof, out):
    """Return proof without the round folder: a leading cd into the checkout goes, and any other mention is replaced."""
    head, folder = str(Path(out) / "head"), str(Path(out))

    def clean(text):
        return text.removeprefix(f"cd {head} && ").replace(head, ".").replace(folder, "<tmp>")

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


def line_comment(item, claim, spot, seats):
    """Return the line comment of one new problem on spot, its first and last line.

    It holds the subject, why it matters, the fix, the kind of the reviewer that raised it, who found and who proved
    it with the models of the plan's seats, the proof, and the hidden tag, in the order ticket #43 lists them.
    """
    models = {entry["seat"]: entry["model"].capitalize() for entry in seats}
    seat, (first, last) = claim["seat"], spot
    body = (f"**issue (blocking): {inline(claim['subject'])}**\n\n{inline(sentence(claim['why']))}\n\n"
            f"**Fix:** {inline(sentence(claim['fix']))}\n\n**Kind:** {KIND[seat]}\n\n"
            f"<details><summary>Details</summary>\n\n**Found by:** {seat.replace('_', '-')} reviewer ({models[seat]})\n\n"
            f"**Proven by:** checker ({models['verifier']}), {HOW[item['proof']['kind']]}\n\n"
            f"{proof_block(item['proof'])}\n</details>\n\n"
            f"<!-- keel-defect id={item['id']} -->")
    comment = {"path": item["file"], "line": last, "side": "RIGHT", "body": body}
    if last > first:
        comment.update(start_line=first, start_side="RIGHT")
    return comment


def found_row(number, item, claim, spot):
    """Return the summary row of one new problem, with its hidden tag.

    The problem is its subject, one line; its line comment says the rest. One with no line comment folds why it
    matters, the fix, and the proof under Details.
    """
    where = cell(code(f"{item['file']}:{item['line']}")) if "file" in item else "none"
    text = inline(claim["subject"])
    if not spot:
        text += (f" <details><summary>Details</summary>**Why:** {inline(sentence(claim['why']))} "
                 f"**Fix:** {inline(sentence(claim['fix']))} **Proof:** {proof_text(item['proof'])}</details>")
    return f"| {number} | {KIND[claim['seat']]} | {where} | {cell(text)} <!-- keel-defect id={item['id']} --> |"


def no_test_first(item):
    """Return whether a proven prior defect stays open only because its fix had no failing test first.

    That is when the verifier's whole text is NO_TEST_FIRST, ignoring case, outer space, and a final period, so a
    text that only mentions the phrase never adds the note.
    """
    return item["text"].strip().removesuffix(".").casefold() == NO_TEST_FIRST


def status_text(prior, item):
    """Return a prior defect's Earlier Issues text: the cure appended when item, its verdict now, has no test first.

    The cure an earlier round appended is taken off first, so it is never doubled and goes once the defect is fixed.
    """
    text = prior["text"].removesuffix(f" ({TEST_FIRST_CURE})")
    return f"{text} ({TEST_FIRST_CURE})" if item and no_test_first(item) else text


def render(plan, result, proven, expected, threads):
    """Return review.json and the (reply, thread, action) of each prior problem whose thread is still there.

    A prior problem is still open when the verifier proved it again, otherwise fixed; the summary lists each with
    its status. A new owned problem is a numbered row of the summary, numbers going on from plan's next_number, and
    a line comment too when its line is in a hunk of the pull request's diff. A defect that predates the pull request is not
    posted. expected maps each id to its claim or prior defect; threads maps each thread id to the thread now.
    """
    open_now = {item["id"]: item for item in proven}
    prior_ids = {prior["id"] for prior in plan["prior_defects"]}
    replies = []
    for prior in plan["prior_defects"]:
        thread = threads.get(prior["thread"])
        if thread is None:
            continue
        if prior["id"] in open_now:
            why = f": {TEST_FIRST_CURE}" if no_test_first(open_now[prior["id"]]) else ""
            text = f"{STILL_OPEN}{why}.\n\n**Proof:** {proof_text(open_now[prior['id']]['proof'])}"
            replies.append((text, thread, "unresolveReviewThread" if thread["resolved"] else None))
        else:
            replies.append((f"{FIXED} in `{plan['head'][:7]}`.", thread, None if thread["resolved"] else "resolveReviewThread"))
    new = [item for item in proven if item["owned"] and item["id"] not in prior_ids]
    found, comments = [], []
    for number, item in enumerate(new, plan["next_number"]):
        claim = expected[item["id"]]
        spot = place(item, claim, plan["anchors"])
        if spot:
            comments.append(line_comment(item, claim, spot, plan["seats"]))
        found.append(found_row(number, item, claim, spot))
    status = [f"| {prior['number']} | {status_text(prior, open_now.get(prior['id']))} | "
              f"{STILL_OPEN if prior['id'] in open_now else FIXED} |" for prior in plan["prior_defects"]]
    body = "\n".join([
        f"<!-- keel-review round={plan['round']} head={plan['head']} base={plan['merge_base']} result={result} -->",
        f"## Keel review - round {plan['round']}: {PASSED if result == 'clean' else FAILED}",
        "",
        *(["### Earlier Issues", "", STATUS_HEADERS[0], "|---|---|---|", *status, ""]
          if status else []),
        *([f"### Round {plan['round']} Issues", "", *FOUND_HEADER, *found, ""] if found else []),
        f"Commit reviewed: {plan['head']}",
    ]) + "\n"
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
    round's own issues table are added, each with its number, kind, place, and text. Its proof comes from its line
    comment, or, with none, from the row's own full text; a row whose line comment is gone has no proof. A line
    comment counts only on the first comment of a thread, by an owner, on a counted round's review, in Keel's exact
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
            number, kind, where, text, id_ = int(row[1]), row[2], row[3], row[4], row[5]
            listed.add(id_)
            defect = {"id": id_, "number": number, "seat": SEAT_OF[kind], "where": None if where == "none" else unwrap(where),
                      "text": text, "proof": None, "comment": None, "thread": None}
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
    for name, text in (("verify-prompt", "check the answers and write the verifier's prompt"),
                       ("finish", "check the verdicts and write review.json and replies.json"),
                       ("link", "link each problem of the posted review to its line comment"),
                       ("cleanup", "remove the round's worktree and scratch root, on any outcome")):
        commands.add_parser(name, help=text).add_argument("--out", required=True, help="the round's folder")
    commands.choices["link"].add_argument("--comments", required=True,
                                          help="gh api --paginate --slurp output of the posted review's comments")
    args = parser.parse_args(argv)
    try:
        if args.command == "plan":
            config = keel_config.load_file(args.config)
            planned = plan_round(config, read_json(args.pr, 2), read_pages(args.reviews, 2),
                                 read_pages(args.threads, 2), args.login, args.base, args.repo, args.out, Path.cwd())
            shown = {key: planned[key] for key in ("done", "round", "scope", "head", "seats") if key in planned}
        elif args.command == "verify-prompt":
            shown = {"claims": verify_prompt(args.out, Path.cwd())}
        elif args.command == "finish":
            shown = finish(args.out)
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
