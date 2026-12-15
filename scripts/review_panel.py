#!/usr/bin/env python3
"""Plan one round of Keel review (SPEC section 6) for a pull request.

Reads the project's keel.toml, the changed paths, the ticket, and the prior
round comments, and prints the plan as JSON: the round and its scope, the
classes, the panel, and for each seat its prompt, model, and inputs.

Exit 0 with the plan on stdout. Exit 2 on a config or input problem, with one
line on stderr. Rounds have no cap here: a round past review.round_cap is
planned, and the round record decides split or redesign (SPEC 6.1).
Standard library only.
"""

import argparse
import json
import re
import sys

PANELS = ("interim", "candidate")
SECURITY_INPUTS = ("yes", "no", "unknown")

# Seats always print in this order, so a union of panels names each seat once.
SEAT_ORDER = (
    "gate_weakening",
    "records",
    "reader",
    "correctness",
    "tests_and_simplicity",
    "invariants_lens",
    "breaker",
    "verifier",
)

INTERIM_SEATS = {
    "docs": {"records"},
    "code": {"correctness", "tests_and_simplicity"},
    "test-first": {"correctness", "tests_and_simplicity", "invariants_lens", "breaker"},
    "rules": {"gate_weakening", "correctness"},
}

# The candidate panel replaces the code and test-first seats only (SPEC 6.4).
CANDIDATE_SEATS = {
    **INTERIM_SEATS,
    "code": {"reader", "breaker"},
    "test-first": {"reader", "breaker"},
}

CLASS_ORDER = ("docs", "code", "test-first", "rules")

# SPEC 6.2 fixes these models for every project.
VERIFIER_MODEL = "opus"
SECURITY_MODEL = "opus"

REVIEWER_INPUTS = ["diff", "ticket", "records", "single_source_rules"]
VERIFIER_INPUTS = ["diff", "ticket", "records", "single_source_rules", "invariants", "claims"]

# SPEC 4.2: the project's Keel config is a harness path whatever paths.harness lists.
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


def behind_harness_links(paths, pairs, is_harness):
    """Return the paths behind a harness link, through the link reader, or raise PanelError when there are too many names."""
    import links

    try:
        return links.behind_harness_links(paths, pairs, is_harness)
    except links.TooManyNames as error:
        raise PanelError(2, str(error)) from error


def read_link_targets(repo_dir, revs):
    """Return the (link, target) pairs of every symbolic link at each rev, or raise PanelError naming the problem."""
    import links

    try:
        return set().union(*(links.link_targets(repo_dir, rev) for rev in revs))
    except ValueError as error:
        raise PanelError(2, f"cannot read symbolic links: {error}") from error


def test_first_section(body):
    """Return the ticket's Test first text or None, through the parser of #7."""
    import ticket_sections

    return ticket_sections.parse(body).get("test first")


def flatten(groups):
    """Return every glob of a table of named glob lists."""
    return [glob for globs in groups.values() for glob in globs]


def classes_of(config, paths, ticket, harness=frozenset()):
    """Return the classes of a change from its paths and its ticket.

    Each path in harness (the harness check's printed paths and the symbolic
    links) is rules. Every other path takes the class of the first list that
    names it: harness globs (rules, always including .claude/keel.toml), then
    tests (code), then docs; any other path is code. A path under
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
        if path in harness:
            found.add("rules")
            continue
        found.add(next((name for listed, name in ordered if matches(path, listed)), "code"))
    test_first_globs = flatten(globs.get("test_first", {}))
    if any(matches(path, test_first_globs) for path in paths):
        found.add("test-first")
    text = test_first_section(ticket) if ticket else None
    if text and re.match(r"yes\b", text.strip(), re.I):
        found.add("test-first")
    return found


def panel_of(review):
    """Return review.panel, which is interim when absent."""
    panel = review.get("panel", "interim")
    if panel not in PANELS:
        raise PanelError(2, f"review.panel: expected 'interim' or 'candidate', got {panel!r}")
    return panel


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


def build_plan(
    config, paths, ticket, security, comments, harness_exit=None, harness_printed=None, links=frozenset(),
    link_targets=frozenset(),
):
    """Return the plan of one review round as a JSON-ready dict.

    harness_exit is the exit code of paths.harness_check_command, and
    harness_printed the paths it printed; when that command is set its
    verdict adds the rules panel, so a rename or a path the globs miss never
    passes as code, and each printed path is classed as harness alone. The
    command only adds: links, the changed symbolic link and submodule paths,
    are always harness, and so is each changed path behind a link_targets
    pair (link, target) whose link is harness by name (SPEC section 4.2).
    """
    harness_rules, rules_reason = False, None
    harness, printed = set(links), set()
    if config.get("paths", {}).get("harness_check_command"):
        harness_rules, rules_reason = harness_verdict(harness_exit, harness_printed)
        if harness_exit != 2:
            printed = set(harness_printed)
    paths = [path for path in paths if path]
    if not paths:
        raise PanelError(2, "no changed paths")
    named = ALWAYS_HARNESS + config.get("paths", {}).get("harness", [])
    harness |= printed | behind_harness_links(paths, link_targets, lambda path: path in printed or matches(path, named))
    if security not in SECURITY_INPUTS:
        raise PanelError(2, f"security: expected 'yes', 'no', or 'unknown', got {security!r}")
    review = config.get("review", {})
    panel = panel_of(review)
    number, since = round_of(comments, config.get("project", {}).get("owners", []))
    classes = classes_of(config, paths, ticket, harness)
    if harness_rules:
        classes.add("rules")
    risky = any(matches(path, flatten(config.get("paths", {}).get("risky", {}))) for path in paths)
    table = CANDIDATE_SEATS if panel == "candidate" else INTERIM_SEATS
    names = set().union(*(table[name] for name in classes))
    conditions = {
        "reader": "risky_or_test_first" if risky or "test-first" in classes else None,
        "breaker": "risky_or_test_first" if risky or "test-first" in classes else None,
        "correctness": "harness_or_test_first" if classes & {"rules", "test-first"} else None,
    }
    seats = []
    for name in SEAT_ORDER:
        if name == "verifier":
            seats.append(seat_entry(name, VERIFIER_MODEL, VERIFIER_INPUTS))
            continue
        if name not in names:
            continue
        model = seat_model(name, review.get("models", {}), conditions.get(name))
        item = seat_entry(name, model, reviewer_inputs(name, config))
        if name == "invariants_lens":
            item["lens_text"] = invariants_lens_text(review)
        seats.append(item)
    result = {
        "round": number,
        "scope": "fix_commits" if since else "whole_pr",
        "classes": [name for name in CLASS_ORDER if name in classes],
        "panel": panel,
        "seats": seats,
    }
    if since:
        result["since"] = since
    if rules_reason:
        result["rules_reason"] = rules_reason
    if risky or security != "no":
        result["security_review"] = {"model": SECURITY_MODEL}
    return result


def harness_verdict(harness_exit, harness_printed):
    """Return whether the harness check adds the rules panel, and why when it fails closed.

    The check exits 0 (harness paths only, or none), 1 (mixed), or 2 (could
    not run), and prints every changed harness path, given here as a list. A
    printed path means the
    change touches the harness. A run that failed, or a mixed change with no
    path printed, may hide a harness path, so the round fails closed and
    reviews it as one; what a failed run printed is never read.
    """
    if harness_exit is None:
        raise PanelError(2, "paths.harness_check_command: set, so its exit code is required")
    if harness_exit not in (0, 1, 2):
        raise PanelError(2, f"harness check exit code: expected 0, 1, or 2, got {harness_exit!r}")
    if harness_exit == 2:
        return True, "the harness check exited 2 (could not run), so the change is treated as touching a harness path"
    if harness_printed is None:
        raise PanelError(2, f"paths.harness_check_command: exited {harness_exit}, so the paths it printed are required")
    if harness_printed:
        return True, None
    if harness_exit == 1:
        return True, "the harness check exited 1 (mixed) but printed no harness path, so the change is treated as touching one"
    return False, None


def seat_entry(name, model, inputs):
    """Return one seat of the plan."""
    return {"seat": name, "prompt": f"prompts/{name}.md", "model": model, "inputs": inputs}


def reviewer_inputs(name, config):
    """Return what a reviewer seat is given besides its prompt."""
    inputs = list(REVIEWER_INPUTS)
    if name == "invariants_lens":
        inputs.append("invariants")
    if name == "breaker":
        inputs.append("breaker_invariants")
        if config.get("commands", {}).get("mutation"):
            inputs.append("mutation_survivors")
    return inputs


def invariants_lens_text(review):
    """Return review.invariants_lens_text, which the invariants seat needs."""
    text = review.get("invariants_lens_text")
    if not isinstance(text, str) or not text:
        raise PanelError(2, "review.invariants_lens_text: required for seat 'invariants_lens'")
    return text


def read_text(path, newline=None):
    """Return the text of a file, or raise PanelError naming it."""
    try:
        with open(path, encoding="utf-8", newline=newline) as handle:
            return handle.read()
    except OSError as error:
        raise PanelError(2, f"{path}: cannot read: {error.strerror}") from error


def read_paths(path):
    """Return (paths, links) of a `git diff -z --raw --no-renames` file, every character of a path kept.

    A file in any other form, such as a plain path list, carries no file
    modes, so it is an error rather than a plan that misses a symbolic link.
    """
    import keel_config

    try:
        return keel_config.read_raw_diff(read_text(path, newline=""))
    except ValueError as error:
        raise PanelError(2, f"{path}: expected `git diff -z --raw --no-renames` output: {error}") from error


def read_printed(path):
    """Return the NUL-separated paths the harness check printed, every other character kept."""
    return [item for item in read_text(path, newline="").split("\0") if item]


def main(argv=None):
    """Print the plan; return the process exit code."""
    parser = argparse.ArgumentParser(description="Plan one round of Keel review.")
    parser.add_argument("--config", required=True, help="path of the project's keel.toml")
    parser.add_argument(
        "--paths-file", required=True, help="changed paths and their file modes, as `git diff -z --raw --no-renames` prints them"
    )
    parser.add_argument(
        "--harness-paths-file",
        help="what paths.harness_check_command printed; required when it is set and exits 0 or 1, never read when it exits 2",
    )
    parser.add_argument(
        "--harness-exit",
        type=int,
        help="the exit code of paths.harness_check_command: 0, 1, or 2; required when it is set",
    )
    parser.add_argument("--base", required=True, help="the base commit, whose symbolic links are read")
    parser.add_argument("--head", required=True, help="the head commit, whose symbolic links are read")
    parser.add_argument("--repo-dir", default=".", help="the repository holding both commits, default the current directory")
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
        paths, links = read_paths(args.paths_file)
        harness_printed = None
        if args.harness_paths_file and args.harness_exit != 2:
            harness_printed = read_printed(args.harness_paths_file)
        ticket = read_text(args.ticket_file) if args.ticket_file else None
        comments = []
        if args.comments_file:
            try:
                comments = json.loads(read_text(args.comments_file))["comments"]
            except (ValueError, KeyError, TypeError) as error:
                raise PanelError(2, f"{args.comments_file}: expected {{\"comments\": [...]}}") from error
        targets = read_link_targets(args.repo_dir, (args.base, args.head))
        plan = build_plan(
            config, paths, ticket, args.security, comments, args.harness_exit, harness_printed, links, targets
        )
    except PanelError as error:
        print(error, file=sys.stderr)
        return error.code
    print(json.dumps(plan, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
