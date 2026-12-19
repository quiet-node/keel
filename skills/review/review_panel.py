#!/usr/bin/env python3
"""Plan one round of Keel review for a pull request.

Reads the project's keel.toml, the changed paths, the ticket, and the prior
round comments, and prints the plan as JSON: the round and its scope, the
classes, and for each seat its prompt, model, and inputs.

Exit 0 with the plan on stdout. Exit 2 on a config or input problem, with one
line on stderr. Rounds have no cap here: a round past review.round_cap is
planned, and the round record decides split or redesign.
Standard library only.
"""

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "shared"))  # the shared modules live in shared/, beside skills/

SECURITY_INPUTS = ("yes", "no", "unknown")

# Seats always print in this order, so a union of classes names each seat once.
SEAT_ORDER = (
    "gate_weakening",
    "correctness",
    "tests_and_simplicity",
    "verifier",
)

# Seats whose prompt file is named differently from the seat.
PROMPT_FILES = {"tests_and_simplicity": "tests", "gate_weakening": "rules-weakening"}

SEATS = {
    "docs": {"correctness"},
    "code": {"correctness", "tests_and_simplicity"},
    "test-first": {"correctness", "tests_and_simplicity"},
    "rules": {"gate_weakening", "correctness"},
}

CLASS_ORDER = ("docs", "code", "test-first", "rules")

# These models are fixed for every project.
VERIFIER_MODEL = "opus"
SECURITY_MODEL = "opus"

REVIEWER_INPUTS = ["diff", "ticket", "records", "single_source_rules"]
VERIFIER_INPUTS = ["diff", "ticket", "records", "single_source_rules", "invariants", "claims"]

# The project's Keel config is a harness path whatever paths.harness lists.
ALWAYS_HARNESS = [".claude/keel.toml"]

MARKER = re.compile(r"<!-- keel-review-round: (\d+) head: ([0-9a-f]{40}) -->")
MARKER_LINE = "<!-- keel-review-round: {round} head: {head} -->"
SPLIT_RESULT = "Split or redesign."
# The result line of a round comment that ends the rounds, in either layout.
SPLIT_LINES = {f"**{SPLIT_RESULT}**", f"**Result: {SPLIT_RESULT}**"}


class PanelError(Exception):
    """A problem that stops the plan, with the exit code it maps to."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def load_config(path):
    """Return the parsed keel.toml at path, through the loader of #5."""
    import keel_config

    try:
        return keel_config.load_file(path)
    except keel_config.ConfigError as error:
        raise PanelError(2, str(error)) from error


def matches(path, globs):
    """Tell whether path matches any glob, through the matcher of #5."""
    import keel_config

    return keel_config.matches(path, globs)


def test_first_section(body):
    """Return the ticket's Test first text or None, through the parser of #7."""
    import ticket_sections

    return ticket_sections.parse(body).get("test first")


def flatten(groups):
    """Return every glob of a table of named glob lists."""
    return [glob for globs in groups.values() for glob in globs]


def classes_of(config, paths, ticket):
    """Return the classes of a change from its paths and its ticket.

    Each path takes the class of the first list that names it: harness (rules,
    always including .claude/keel.toml), then tests (code), then docs; any
    other path is code. A path under
    paths.test_first, or a ticket whose Test first section starts with Yes,
    adds test-first.
    """
    globs = config.get("paths", {})
    ordered = (
        (ALWAYS_HARNESS + globs.get("harness", []), "rules"),
        (globs.get("tests", []), "code"),
        (globs.get("docs", []), "docs"),
    )
    found = set()
    for path in paths:
        found.add(next((name for listed, name in ordered if matches(path, listed)), "code"))
    test_first_globs = flatten(globs.get("test_first", {}))
    if any(matches(path, test_first_globs) for path in paths):
        found.add("test-first")
    text = test_first_section(ticket) if ticket else None
    if text and re.match(r"yes\b", text.strip(), re.I):
        found.add("test-first")
    return found


def seat_model(seat, models, condition):
    """Return the configured model of a seat; never pick a default.

    A model entry is a string, or a table keyed by condition and "otherwise".
    """
    entry = models.get(seat)
    if isinstance(entry, dict):
        entry = entry.get(condition or "otherwise")
    if not isinstance(entry, str) or not entry:
        raise PanelError(2, f"no model configured for seat '{seat}'")
    return entry


def owner_comments(comments, owners):
    """Yield (first line, comment) for each comment by an owner, in order.

    GitHub logins ignore case, so the comparison does too. Only the first line
    is a marker, so a marker quoted further down a comment is never read.
    """
    owners = {owner.casefold() for owner in owners}
    for comment in comments:
        login = (comment.get("author") or {}).get("login") or ""
        if login.casefold() in owners:
            yield comment.get("body", "").split("\n", 1)[0].strip(), comment


def round_of(comments, owners):
    """Return the round number and the head of the last round, if any.

    Only a comment by an owner whose first line is the round marker counts,
    so a quoted or planted marker never moves the round. GitHub logins ignore
    case, so the comparison does too. With no owners no marker could count, so
    that is an error rather than a silent round 1. A counted round whose result
    line is split or redesign ends the rounds, so a further round is an error.
    """
    if comments and not owners:
        raise PanelError(2, "project.owners: required to count round markers")
    heads = []
    for first_line, comment in owner_comments(comments, owners):
        found = MARKER.fullmatch(first_line)
        if found:
            heads.append(found.group(2))
            if SPLIT_LINES & {line.strip() for line in comment["body"].split("\n")}:
                raise PanelError(
                    2,
                    f"round {found.group(1)} recorded split or redesign: "
                    "run no further round; split or redesign the pull request",
                )
    return len(heads) + 1, heads[-1] if heads else None


def build_plan(config, paths, ticket, security, comments):
    """Return the plan of one review round as a JSON-ready dict."""
    paths = [path for path in paths if path]
    if not paths:
        raise PanelError(2, "no changed paths")
    if security not in SECURITY_INPUTS:
        raise PanelError(2, f"security: expected 'yes', 'no', or 'unknown', got {security!r}")
    review = config.get("review", {})
    number, since = round_of(comments, config.get("project", {}).get("owners", []))
    classes = classes_of(config, paths, ticket)
    risky = any(matches(path, flatten(config.get("paths", {}).get("risky", {}))) for path in paths)
    names = set().union(*(SEATS[name] for name in classes))
    conditions = {"correctness": "harness_or_test_first" if classes & {"rules", "test-first"} else None}
    seats = []
    for name in SEAT_ORDER:
        if name == "verifier":
            seats.append(seat_entry(name, VERIFIER_MODEL, VERIFIER_INPUTS))
            continue
        if name not in names:
            continue
        model = seat_model(name, review.get("models", {}), conditions.get(name))
        seats.append(seat_entry(name, model, REVIEWER_INPUTS))
    result = {
        "round": number,
        "scope": "fix_commits" if since else "whole_pr",
        "classes": [name for name in CLASS_ORDER if name in classes],
        "seats": seats,
    }
    if since:
        result["since"] = since
    if risky or security != "no":
        result["security_review"] = {"model": SECURITY_MODEL}
    return result


def seat_entry(name, model, inputs):
    """Return one seat of the plan."""
    return {"seat": name, "prompt": f"skills/review/{PROMPT_FILES.get(name, name)}.md", "model": model, "inputs": list(inputs)}


def read_text(path, newline=None):
    """Return the text of a file, or raise PanelError naming it."""
    try:
        with open(path, encoding="utf-8", newline=newline) as handle:
            return handle.read()
    except OSError as error:
        raise PanelError(2, f"{path}: cannot read: {error.strerror}") from error


def read_paths(path):
    """Return the NUL-separated paths of a file, every other character kept.

    A non-empty file with no NUL was written one path per line, which would
    read as a single path, so it is an error rather than a wrong class.
    """
    text = read_text(path, newline="")
    if text and "\0" not in text:
        raise PanelError(2, f"{path}: expected NUL-separated paths, as `git diff -z` prints them")
    return [item for item in text.split("\0") if item]


def main(argv=None):
    """Print the plan; return the process exit code."""
    parser = argparse.ArgumentParser(description="Plan one round of Keel review.")
    parser.add_argument("--config", required=True, help="path of the project's keel.toml")
    parser.add_argument(
        "--paths-file", required=True, help="changed paths, NUL-separated, as `git diff -z --no-renames --name-only` prints them"
    )
    parser.add_argument("--ticket-file", help="the ticket body, as Markdown")
    parser.add_argument(
        "--security",
        choices=SECURITY_INPUTS,
        default="unknown",
        help="whether the ticket marks the change security-sensitive",
    )
    parser.add_argument(
        "--comments-file", help="prior comments, as `gh pr view <n> --json comments` prints them"
    )
    args = parser.parse_args(argv)
    try:
        config = load_config(args.config)
        paths = read_paths(args.paths_file)
        ticket = read_text(args.ticket_file) if args.ticket_file else None
        comments = []
        if args.comments_file:
            try:
                comments = json.loads(read_text(args.comments_file))["comments"]
            except (ValueError, KeyError, TypeError) as error:
                raise PanelError(2, f"{args.comments_file}: expected {{\"comments\": [...]}}") from error
        plan = build_plan(config, paths, ticket, args.security, comments)
    except PanelError as error:
        print(error, file=sys.stderr)
        return error.code
    print(json.dumps(plan, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
