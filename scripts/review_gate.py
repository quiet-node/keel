#!/usr/bin/env python3
"""Decide the keel/review commit status of a pull request's head (SPEC sections 6.1 and 9).

The gate applies only to a pull request whose author is a listed owner; for any
other it posts nothing, so a stranger's pull request on the same head commit
can never move that commit's status. A pull request whose base is not the
default branch gets `failure`.

The status is `success` only when the owner's account has posted a clean round
comment for the head, or a mechanical comment for a head that only merges the
default branch into a head that passes. It is `pending` when no such comment
names the head, and `failure` when the deciding comment is not clean or does
not hold.

Only comments whose author is a listed owner are read. If anyone else has
edited any of them, or an edit history is longer than one page, the head gets
`failure`: once a comment is edited its text no longer shows which head it was
for, so tampering with a later round never brings back an earlier one. Among
the rest, the last one whose first line names the head decides.
Comment text is data: it is parsed, never run, and never copied into the status
description, which is built from fixed text and hashes only.

Usage:
  review_gate.py scope --pull PULL --config KEEL_TOML
  review_gate.py decide --pull PULL --pr-file PAGES --latest LATEST --config KEEL_TOML
      --default-branch NAME --repo-dir DIR --default-ref REF [--pull-ref REF] --out STATUS

PULL is the pull request as the REST API gives it. PAGES is what `gh api graphql
--paginate --slurp` prints for review_gate.graphql, and LATEST what it prints
for the commit's statuses. `scope` prints `true` when the gate applies
and `false` when it must post nothing. `decide` writes STATUS, a JSON body for
the commit status API, only when it differs from the latest keel/review status,
so a run that changes nothing posts nothing. DIR is a shallow checkout of the
default branch; for a mechanical comment the gate fetches the history and the
head named by --pull-ref into it. Exit 0 on success. Exit 2 with one line on
stderr when an input cannot be read, the head moved, or the fetch fails, so no
status is written. Standard library only.
"""

import argparse
import json
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import keel_config
import round_comment
from review_panel import MARKER, first_line, is_owner

CONTEXT = "keel/review"
GATE_LOGIN = "github-actions[bot]"
PULL_REF = re.compile(r"refs/pull/[0-9]+/head")
TAMPERED = "an owner's comment on this pull request was edited by someone other than an owner"
NOT_CLEAN = {
    "not_clean": "is not clean",
    "split_or_redesign": "needs a split or redesign",
    "waiting_on_owner": "waits on an owner choice",
}


class GateError(Exception):
    """Input the gate cannot read, so it writes no status."""


@dataclass(frozen=True)
class Status:
    """One commit status: its state, its one-line description, and the comment it rests on."""

    state: str
    description: str
    target_url: str | None = None


@dataclass(frozen=True)
class Pull:
    """The facts of a pull request the gate reads: its author, its head commit, and its base branch."""

    author: str | None
    head: str
    base: str

    @classmethod
    def from_rest(cls, data):
        """Return the pull request of one REST pull object; raise GateError on an object of the wrong shape."""
        try:
            head, base = data["head"]["sha"], data["base"]["ref"]
        except (KeyError, TypeError) as error:
            raise GateError("pull request: expected head.sha and base.ref") from error
        if not isinstance(head, str) or not round_comment.HASH.fullmatch(head) or not isinstance(base, str):
            raise GateError("pull request: head.sha is not a full commit hash or base.ref is not a name")
        return cls(author=login_of(data.get("user")), head=head, base=base)


@dataclass(frozen=True)
class Comment:
    """One pull request comment as the gate reads it.

    editors holds the login of every edit's editor, None for an editor GitHub
    no longer names; edits_complete is False when the history has more edits
    than one page holds.
    """

    author: str | None
    editors: tuple
    edits_complete: bool
    body: str
    url: str

    @classmethod
    def from_node(cls, node):
        """Return the comment of one GraphQL comment node; raise GateError on a node of the wrong shape."""
        if not isinstance(node, dict) or not isinstance(node.get("body"), str) or not isinstance(node.get("url"), str):
            raise GateError("comment: expected an object with a body and a url")
        edits = node.get("userContentEdits")
        if not isinstance(edits, dict) or not isinstance(edits.get("nodes"), list) or not isinstance(edits.get("totalCount"), int):
            raise GateError("comment: expected userContentEdits with totalCount and nodes")
        editors = [login_of(edit.get("editor")) if isinstance(edit, dict) else None for edit in edits["nodes"]]
        if node.get("editor") is not None:
            editors.append(login_of(node["editor"]))
        return cls(
            author=login_of(node.get("author")),
            editors=tuple(editors),
            edits_complete=edits["totalCount"] <= len(edits["nodes"]),
            body=node["body"].replace("\r\n", "\n"),
            url=node["url"],
        )


def login_of(actor):
    """Return the login of a GraphQL actor, or None when GitHub gives none."""
    if isinstance(actor, dict) and isinstance(actor.get("login"), str) and actor["login"]:
        return actor["login"]
    return None


def read_pull_request(pages):
    """Return (head, comments) from the pages of the gate's GraphQL query.

    Every page must name the same head: a head that moved while the comments
    were read could pair a verdict with the wrong commit.
    """
    if not isinstance(pages, list) or not pages:
        raise GateError("expected a non-empty list of pages")
    heads, comments = set(), []
    for number, page in enumerate(pages, start=1):
        try:
            pull = page["data"]["repository"]["pullRequest"]
            nodes = pull["comments"]["nodes"]
            head = pull["headRefOid"]
        except (KeyError, TypeError) as error:
            raise GateError(f"page {number}: not the gate's query result") from error
        if not isinstance(head, str) or not round_comment.HASH.fullmatch(head):
            raise GateError(f"page {number}: headRefOid is not a full commit hash")
        if not isinstance(nodes, list):
            raise GateError(f"page {number}: comments.nodes is not a list")
        heads.add(head)
        comments.extend(Comment.from_node(node) for node in nodes)
    if len(heads) != 1:
        raise GateError("the head moved while the comments were read")
    return heads.pop(), comments


def untouched(comment, owners):
    """Tell whether every edit of the comment was made by a listed owner, with the whole history read."""
    return comment.edits_complete and all(is_owner(editor, owners) for editor in comment.editors)


def named_head(comment):
    """Return the head that the comment's first line names as a round or mechanical marker, or None."""
    line = first_line(comment.body)
    found = MARKER.fullmatch(line)
    if found:
        return found.group(2)
    found = round_comment.MECHANICAL.fullmatch(line)
    return found.group(1) if found else None


def parse_round(body):
    """Return the record of a round comment, or None when the comment does not hold one where it must.

    The record is read only from lines 2 to 4, and the comment must start with
    exactly what round_comment.render gives for it: the marker, the record
    block, and the verdict. A record planted further down, in an agent's report,
    is never read.
    """
    lines = body.split("\n", 4)
    if len(lines) < 5 or lines[1] != round_comment.RECORD_OPEN or lines[3] != round_comment.RECORD_CLOSE:
        return None
    try:
        record = json.loads(lines[2])
        head = round_comment.render(record)
    except (ValueError, RecursionError, round_comment.RecordError, KeyError, TypeError, AttributeError):
        return None
    return record if body.startswith(head) else None


def short(sha):
    """Return the first 7 characters of a hash, as GitHub shows it."""
    return sha[:7]


def link_of(comment):
    """Return the comment's URL when it is a GitHub pull request comment URL, else None."""
    return comment.url if round_comment.PART_URL.fullmatch(comment.url) else None


def evaluate(head, base, comments, owners, merge_check, seen):
    """Return the status of head on base from the owners' comments; seen holds the heads already on this chain."""
    deciding = next((comment for comment in reversed(comments) if named_head(comment) == head), None)
    if deciding is None:
        return Status("pending", f"no Keel review round for head {short(head)}")
    url = link_of(deciding)
    mechanical = round_comment.MECHANICAL.fullmatch(first_line(deciding.body))
    if mechanical:
        from_head = mechanical.group(2)
        failed = Status("failure", f"mechanical round for head {short(head)} does not hold", url)
        if from_head == head or from_head in seen:
            return failed
        if evaluate(from_head, base, comments, owners, merge_check, seen | {head}).state != "success":
            return failed
        if not merge_check(head, from_head):
            return failed
        return Status("success", f"mechanical round for head {short(head)} after clean head {short(from_head)}", url)
    record = parse_round(deciding.body)
    if record is None or record["head"] != head:
        return Status("failure", f"round comment for head {short(head)} has an invalid record", url)
    number = record["round"]
    if record.get("base_ref") != base:
        reviewed = record.get("base_ref", "no recorded base")[:40]
        return Status("pending", f"Keel review round {number} for head {short(head)} was reviewed against {reviewed}", url)
    if record["result"] != "clean":
        return Status("failure", f"Keel review round {number} for head {short(head)} {NOT_CLEAN[record['result']]}", url)
    return Status("success", f"clean Keel review round {number} for head {short(head)}", url)


def decide(head, base, comments, owners, merge_check):
    """Return the keel/review status of head on the base branch named base; a round counts only for that base.

    merge_check(head, from_head) tells whether head only merges a commit of the
    default branch into from_head, with nothing added; it is asked only for a
    mechanical comment whose from head itself passes.
    """
    by_owners = [comment for comment in comments if is_owner(comment.author, owners)]
    tampered = next((comment for comment in by_owners if not untouched(comment, owners)), None)
    if tampered is not None:
        return Status("failure", TAMPERED, link_of(tampered))
    return evaluate(head, base, by_owners, owners, merge_check, frozenset())


def in_scope(pull, owners):
    """Tell whether the gate applies to the pull request: its author is an owner, or the config is invalid.

    With an invalid config (owners None) the gate applies, so it can post failure.
    """
    return owners is None or is_owner(pull.author, owners)


def status_of(pull, comments, owners, default_branch, merge_check):
    """Return the keel/review status of an in-scope pull request's head."""
    if owners is None:
        return Status("failure", "Keel config on the default branch is invalid")
    if pull.base != default_branch:
        return Status("failure", f"pull request for head {short(pull.head)} does not target the default branch")
    return decide(pull.head, pull.base, comments, owners, merge_check)


def latest_of(pages):
    """Return (state, description) of the newest keel/review status the gate itself set, from a commit's status pages, or None.

    The pages list the commit's statuses newest first, each with its creator; a status any other
    account set is skipped, so it can never stand in for the gate's own. GitHub allows a status with
    no description; its description is None here, so any decided status differs from it.
    """
    if not isinstance(pages, list) or not pages:
        raise GateError("statuses: expected a non-empty list of pages")
    for page in pages:
        if not isinstance(page, list):
            raise GateError("statuses: expected every page to be a list")
        for entry in page:
            if not isinstance(entry, dict) or entry.get("context") != CONTEXT:
                continue
            if login_of(entry.get("creator")) != GATE_LOGIN:
                continue
            if not isinstance(entry.get("state"), str):
                raise GateError("statuses: keel/review has no state")
            description = entry.get("description")
            return entry["state"], description if isinstance(description, str) else None
    return None


def changed(status, latest):
    """Tell whether status differs in state or description from latest, the (state, description) on the commit."""
    return latest != (status.state, status.description)


def git_merge_check(repo_dir, default_ref, pull_ref=None):
    """Return a merge check that reads the commits in the repository at repo_dir.

    A head passes when it has exactly two parents, the first is from_head, the
    second is reachable from default_ref, and its tree equals the tree git
    writes for the automatic merge of the two, which fails on a conflict. With
    pull_ref, the first check fetches the pull request head named by pull_ref
    from origin, with the whole history of a shallow checkout, and raises
    GateError when the fetch fails. Git reads objects only here: no checkout,
    no hook, and no command of the repository runs. Any other git error fails
    the check.
    """
    fetched = []

    def git(*args):
        """Run git with args in the repository and return the finished process."""
        return subprocess.run(
            ["git", "-C", repo_dir, *args], capture_output=True, text=True, check=False, timeout=120
        )

    def fetch():
        """Fetch the pull request head and the missing history once; raise GateError when that fails."""
        if fetched or pull_ref is None:
            return
        if not PULL_REF.fullmatch(pull_ref):
            raise GateError(f"--pull-ref: expected refs/pull/<number>/head, got {pull_ref!r}")
        shallow = git("rev-parse", "--is-shallow-repository").stdout.strip() == "true"
        depth = ["--unshallow"] if shallow else []
        done = git("fetch", "--no-tags", *depth, "origin", f"+{pull_ref}:refs/keel/pull-head")
        if done.returncode != 0:
            raise GateError(f"cannot fetch {pull_ref}: {done.stderr.strip()[:200]}")
        fetched.append(pull_ref)

    def check(head, from_head):
        """Tell whether head only merges a commit of the default branch into from_head, with nothing added."""
        if not (round_comment.HASH.fullmatch(head) and round_comment.HASH.fullmatch(from_head)):
            return False
        fetch()
        listed = git("rev-list", "--parents", "-n", "1", head)
        commits = listed.stdout.split()
        if listed.returncode != 0 or len(commits) != 3 or commits[0] != head or commits[1] != from_head:
            return False
        merged_in = commits[2]
        if git("merge-base", "--is-ancestor", merged_in, default_ref).returncode != 0:
            return False
        merge = git("merge-tree", "--write-tree", "--no-messages", from_head, merged_in)
        tree = git("rev-parse", "--verify", "--end-of-options", f"{head}^{{tree}}")
        if merge.returncode != 0 or tree.returncode != 0:
            return False
        return merge.stdout.split("\n", 1)[0].strip() == tree.stdout.strip()

    return check


def owners_of(config_path):
    """Return project.owners of the config at config_path, or None when the config is invalid."""
    try:
        return keel_config.load_file(config_path)["project"]["owners"]
    except keel_config.ConfigError:
        return None


def read_json(path):
    """Return the JSON value in the file at path; raise GateError when it cannot be read."""
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError) as error:
        raise GateError(f"{path}: {error}") from error


def write_status(args):
    """Decide the status of the pull request's head and write it to args.out when it changed."""
    pull = Pull.from_rest(read_json(args.pull))
    head, comments = read_pull_request(read_json(args.pr_file))
    if head != pull.head:
        raise GateError("the head moved since the pull request was read")
    latest = latest_of(read_json(args.latest))
    owners = owners_of(args.config)
    status = status_of(pull, comments, owners, args.default_branch, git_merge_check(args.repo_dir, args.default_ref, args.pull_ref))
    if not changed(status, latest):
        return
    body = {"state": status.state, "context": CONTEXT, "description": status.description}
    if status.target_url:
        body["target_url"] = status.target_url
    Path(args.out).write_text(json.dumps(body) + "\n", encoding="utf-8")


def main(argv=None):
    """Run one subcommand and return the exit code."""
    parser = argparse.ArgumentParser(description="Decide the keel/review status of a pull request's head.")
    commands = parser.add_subparsers(dest="command", required=True)
    pull_help = "the pull request as the REST API gives it"
    config_help = "the keel.toml of the default branch"
    scoping = commands.add_parser("scope", help="print true when the gate applies to the pull request, else false")
    scoping.add_argument("--pull", required=True, help=pull_help)
    scoping.add_argument("--config", required=True, help=config_help)
    deciding = commands.add_parser("decide", help="write the status of the head when it changed")
    deciding.add_argument("--pull", required=True, help=pull_help)
    deciding.add_argument("--pr-file", required=True, help="the pages of review_gate.graphql, as gh api --paginate --slurp prints them")
    deciding.add_argument("--latest", required=True, help="the commit's status pages, as gh api --paginate --slurp prints them")
    deciding.add_argument("--config", required=True, help=config_help)
    deciding.add_argument("--default-branch", required=True, help="the name of the default branch")
    deciding.add_argument("--repo-dir", required=True, help="a checkout of the default branch")
    deciding.add_argument("--default-ref", required=True, help="the commit of the default branch in the repo dir")
    deciding.add_argument("--pull-ref", help="refs/pull/<number>/head, fetched into the repo dir for a mechanical comment")
    deciding.add_argument("--out", required=True, help="where to write the status as JSON")
    args = parser.parse_args(argv)
    try:
        if args.command == "scope":
            print("true" if in_scope(Pull.from_rest(read_json(args.pull)), owners_of(args.config)) else "false")
        else:
            write_status(args)
    except GateError as error:
        print(f"review_gate: cannot decide: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
