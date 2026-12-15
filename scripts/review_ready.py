#!/usr/bin/env python3
"""Tell whether a pull request is ready for a round of Keel review (SPEC section 6.1).

A pull request is ready when the project's required CI check is green at its
head and, when it closes a milestone ticket, an owner comment confirms a trial
of one of its commits. Exit 0 prints {"trial": null} or {"trial": {"commit":
<hash>, "later_commits": [<hash>, ...]}}, the trial the round comment names.
Exit 1 with one "not ready:" line on stderr when the round must wait. Exit 2
with one line on stderr on a config or input problem. Standard library only.
"""

import argparse
import json
import re
import sys

from review_panel import owner_first_lines

LINKS = ("Closes", "Part of")
TRIAL = re.compile(r"Trial ([0-9a-f]{40}):.*")
HASH = re.compile(r"[0-9a-f]{40}")


class ReadyError(Exception):
    """A pull request that is not ready (code 1), or an input problem (code 2)."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def required_check(config):
    """Return review.required_check, which lead mode needs to know which check must be green."""
    name = config.get("review", {}).get("required_check")
    if not name:
        raise ReadyError(2, "review.required_check: required to run a review round in lead mode")
    return name


def check_is_green(runs, name):
    """Return True when at least one run of check name exists and every one completed with success."""
    named = [run for run in runs if run.get("name") == name]
    return bool(named) and all(run.get("status") == "completed" and run.get("conclusion") == "success" for run in named)


def needs_trial(config, ticket, link, labels):
    """Return True when the pull request closes a milestone ticket or one with the trial label."""
    if link != "Closes":
        return False
    trial_label = config.get("labels", {}).get("owner_trial")
    return ticket in config.get("tickets", {}).get("milestones", []) or (trial_label is not None and trial_label in labels)


def last_trial(comments, owners):
    """Return the commit named by the last owner comment whose first line is `Trial <hash>:`, or None."""
    tried = None
    for first_line in owner_first_lines(comments, owners):
        found = TRIAL.fullmatch(first_line)
        if found:
            tried = found.group(1)
    return tried


def ready(config, check_runs, ticket, link, labels, comments, commits):
    """Return the trial a ready pull request records, or raise ReadyError.

    check_runs is the "check_runs" list of the head. commits is every commit
    of <base>..<head>, head first, as (hash, parents) pairs.
    """
    name = required_check(config)
    head = commits[0][0]
    if not check_is_green(check_runs, name):
        raise ReadyError(1, f"not ready: check {name!r} is not green at {head}")
    if not needs_trial(config, ticket, link, labels):
        return {"trial": None}
    tried = last_trial(comments, config["project"]["owners"])
    if tried is None:
        raise ReadyError(1, f"not ready: #{ticket} needs the owner's trial of a commit of this pull request")
    if tried not in dict(commits):
        raise ReadyError(1, f"not ready: trial commit {tried} is not in this pull request")
    return {"trial": {"commit": tried, "later_commits": later_commits(commits, tried)}}


def later_commits(commits, tried):
    """Return, oldest first, every commit of the pull request the trial did not cover.

    A commit is covered when the tried commit reaches it through its parents.
    A merge whose other parents are all outside the pull request brings in
    only the default branch, so it is left out; a merge of any other branch
    brings in untried code, so it is named with that branch's commits.
    """
    parents = dict(commits)
    covered, stack = set(), [tried]
    while stack:
        commit = stack.pop()
        if commit in parents and commit not in covered:
            covered.add(commit)
            stack.extend(parents[commit])
    later = [
        commit
        for commit, its_parents in commits
        if commit not in covered and (len(its_parents) <= 1 or any(parent in parents for parent in its_parents[1:]))
    ]
    return list(reversed(later))


def read_json(path, key):
    """Return the list under key in the JSON object of the file at path, or raise ReadyError naming the file."""
    try:
        with open(path, encoding="utf-8") as handle:
            value = json.load(handle)[key]
    except OSError as error:
        raise ReadyError(2, f"{path}: cannot read: {error.strerror}") from error
    except (ValueError, KeyError, TypeError) as error:
        raise ReadyError(2, f'{path}: expected {{"{key}": [...]}}') from error
    if not isinstance(value, list):
        raise ReadyError(2, f'{path}: expected {{"{key}": [...]}}')
    return value


def read_commits(path):
    """Return the (hash, parents) pairs that `git rev-list --parents` wrote, newest first."""
    try:
        with open(path, encoding="utf-8") as handle:
            lines = handle.read().splitlines()
    except OSError as error:
        raise ReadyError(2, f"{path}: cannot read: {error.strerror}") from error
    commits = []
    for line in lines:
        hashes = line.split()
        if not hashes or not all(HASH.fullmatch(value) for value in hashes):
            raise ReadyError(2, f"{path}: expected `git rev-list --topo-order --parents` lines, got {line!r}")
        commits.append((hashes[0], hashes[1:]))
    if not commits:
        raise ReadyError(2, f"{path}: no commits: the pull request has no commit after its base")
    return commits


def load_config(path):
    """Return the parsed keel.toml at path, or raise ReadyError with the loader's problems."""
    import keel_config

    try:
        return keel_config.load_file(path)
    except keel_config.ConfigError as error:
        raise ReadyError(2, str(error)) from error


def main(argv=None):
    """Print the readiness verdict; return the process exit code."""
    parser = argparse.ArgumentParser(description="Tell whether a pull request is ready for a round of Keel review.")
    parser.add_argument("--config", required=True, help="path of the project's keel.toml")
    parser.add_argument(
        "--check-runs-file",
        required=True,
        help="the head's check runs, as `gh api repos/<repo>/commits/<head>/check-runs` prints them",
    )
    parser.add_argument("--ticket", required=True, type=int, help="the ticket number the pull request names")
    parser.add_argument("--link", required=True, choices=LINKS, help="how the pull request names its ticket")
    parser.add_argument("--labels-file", required=True, help="the ticket's labels, as `gh issue view <t> --json labels` prints them")
    parser.add_argument("--comments-file", required=True, help="the comments, as `gh pr view <n> --json comments` prints them")
    parser.add_argument(
        "--commits-file", required=True, help="`git rev-list --topo-order --parents <base>..<head>` output"
    )
    args = parser.parse_args(argv)
    try:
        config = load_config(args.config)
        labels = [label.get("name") for label in read_json(args.labels_file, "labels") if isinstance(label, dict)]
        verdict = ready(
            config,
            read_json(args.check_runs_file, "check_runs"),
            args.ticket,
            args.link,
            labels,
            read_json(args.comments_file, "comments"),
            read_commits(args.commits_file),
        )
    except ReadyError as error:
        print(error, file=sys.stderr)
        return error.code
    print(json.dumps(verdict))
    return 0


if __name__ == "__main__":
    sys.exit(main())
