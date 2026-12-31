#!/usr/bin/env python3
"""Check a pull request against the Keel rules: ticket, branch, title, size, and rules paths.

    check_pr.py INPUTS --base REV --head REV [--ticket-file F] [--repo-dir DIR]
    check_pr.py --ticket-number (--event-path E | --body-file F)
    check_pr.py --ticket-type --ticket-file F

INPUTS is either --event-path E, a GitHub `pull_request` event file, or the three files
--title-file, --body-file, and --branch-file. Pull request text is read from files only, so a
caller never puts it in a command line. --ticket-file holds the referenced issue as the GitHub
REST API returns it (`gh api repos/<repo>/issues/<n>`). --base and --head are git revisions in
--repo-dir (default `.`). The pull request is judged on the tree a squash merge of head into base
lands, as `git merge-tree --write-tree` builds it.

The config is always `.claude/keel.toml` at the base commit, never the working tree or the head,
so a pull request cannot change the rules it is judged by.

Each check prints one line, `PASS <id>` or `FAIL <id>: <reason>`, or `SKIP <id>` when it does not
apply. All checks run after a failure. Checks: ticket-ref (exactly one ticket, an issue written by
an owner), branch (`<type>/<n>-<slug>`, its type the ticket's type), title, size, rules-alone.

The ticket's type is its one `type: <type>` label; a ticket with no `type:` label names it in a
Type section of its body.

--ticket-number prints the one ticket number the body names, so a caller can fetch the issue.
--ticket-type prints the ticket's type, exits 1 with one line on stderr when it has none, or exits 2
when the file holds no ticket.

Exit 0 when no line is FAIL, 1 when any is, 2 when the config or an input is unusable, with one
escaped line on stderr. Python 3 standard library only.
"""

import argparse
import json
import re
import sys
import unicodedata
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "shared"))  # the shared modules live in shared/, beside skills/

import check_commit_title  # noqa: E402
import keel_config  # noqa: E402
import ticket_sections  # noqa: E402

BRANCH = re.compile(r"(?P<type>[^/]+)/(?P<number>\d+)-(?P<slug>.+)", re.ASCII)
SLUG = re.compile(r"[a-z0-9-]+", re.ASCII)
CONFIG_FILE = ".claude/keel.toml"
SKIP = "skip"
LISTED_PATHS = 20
REGULAR_MODES = frozenset({"100644", "100755"})
LINE_BREAK = re.compile(rb"\r\n|\r|\n")
BARE_CR = re.compile(rb"\r(?!\n)")
# Caps on inputs: GitHub's title and body limits, git's branch name limit, and room for the JSON.
MAX_TITLE = 256
MAX_BODY = 65536
MAX_BRANCH_BYTES = 255
MAX_EVENT_BYTES = 25 << 20
MAX_TICKET_BYTES = 1 << 20


class TicketTypeError(ValueError):
    """The ticket's `type:` labels do not name one known type."""


class InputError(Exception):
    """An input, a revision, or a git command that cannot be used."""


@dataclass
class Diff:
    """What a pull request lands: added lines per path, every changed path, and the rules paths."""

    added: dict
    paths: list
    rules: list


def author_of(issue, number):
    """Return the login that wrote issue number, or None when issue is not that readable issue."""
    if not isinstance(issue, dict) or issue.get("number") != number:
        return None
    user = issue.get("user")
    login = user.get("login") if isinstance(user, dict) else None
    return login if isinstance(login, str) and login else None


def ticket_ref_problems(refs, issue, owners):
    """Return why the body does not name exactly one ticket of this repository written by an owner."""
    if len(refs) != 1:
        return [f"found {len(refs)} ticket references"]
    repository, number = refs[0]
    if repository is not None:
        return [f"#{number} names the repository '{repository}': write #{number} for a ticket of this repository"]
    login = author_of(issue, number)
    if login is None:
        return [f"issue #{number} could not be read"]
    if "pull_request" in issue:
        return [f"#{number} is a pull request, not a ticket"]
    if login.casefold() not in {owner.casefold() for owner in owners}:
        return [f"issue #{number} is written by '{login}', not an owner"]
    return []


def is_grandfathered(branch, config):
    """Tell whether branch was open at adoption and keeps its old name."""
    return branch in config.get("branches", {}).get("grandfathered", [])


def ticket_labels(issue):
    """Return the label names of the ticket JSON; anything that is not a text name is left out."""
    labels = issue.get("labels") if isinstance(issue, dict) else None
    names = (label.get("name") for label in (labels if isinstance(labels, list) else []) if isinstance(label, dict))
    return {name for name in names if isinstance(name, str)}


def ascii_lower(text):
    """Return ASCII text in lowercase and any other text unchanged, so no other letter folds into one."""
    return text.lower() if text.isascii() else text


def ticket_type(issue):
    """Return the type of the ticket JSON: its one `type:` label, else its Type section, else "".

    ASCII text is lowercased; other text is left as written, so it never equals a type.

    Label text is untrusted, so only the label `type: <type>` of a known type counts, in any ASCII
    letter case. Raises TicketTypeError for another `type:` label or for more than one: the Type section
    does not then stand in.
    """
    found = sorted(name for name in ticket_labels(issue) if name.casefold().startswith("type:"))
    if len(found) > 1:
        raise TicketTypeError(f"the ticket has more than one type label: {', '.join(repr(name) for name in found)}")
    if found:
        kind = ascii_lower(found[0]).removeprefix("type: ")
        if kind == ascii_lower(found[0]) or kind not in check_commit_title.TYPES:
            raise TicketTypeError(f"unknown type label '{found[0]}'; valid labels: type: <{'|'.join(check_commit_title.TYPES)}>")
        return kind
    body = issue.get("body") if isinstance(issue, dict) else None
    sections = ticket_sections.parse(body if isinstance(body, str) else "")
    return ascii_lower(ticket_sections.parse_type(sections.get("type", "")))


def branch_problems(branch, ticket_number, issue, config):
    """Return why branch is not <type>/<n>-<slug> for the ticket; a grandfathered branch is exempt."""
    if is_grandfathered(branch, config):
        return []
    match = BRANCH.fullmatch(branch)
    if not match:
        return [f"branch '{branch}' is not <type>/<n>-<slug>"]
    kind, number, slug = match.group("type", "number", "slug")
    problems = []
    wanted = None
    if author_of(issue, ticket_number) is not None:
        try:
            wanted = ticket_type(issue)
        except TicketTypeError as error:
            problems.append(str(error))
    if kind not in check_commit_title.TYPES:
        problems.append(f"branch type '{kind}' is not a commit type")
    elif wanted is not None and wanted != kind:
        problems.append(f"branch type '{kind}' differs from ticket type '{wanted}'")
    if not SLUG.fullmatch(slug):
        problems.append(f"branch slug '{slug}' is not lowercase letters, digits, and hyphens")
    if ticket_number is not None and number != str(ticket_number):
        problems.append(f"branch number {number} differs from ticket {ticket_number}")
    return problems


def title_type(title):
    """Return the commit type of a title that check_commit_title accepted."""
    for mark in "(!:":
        title = title.partition(mark)[0]
    return title


def title_problems(title, branch, config):
    """Return why title is not a valid commit title whose type is the branch prefix."""
    errors = check_commit_title.check_title(title, config.get("commits", {}).get("scopes", []), False)
    if errors or is_grandfathered(branch, config):
        return errors
    match = BRANCH.fullmatch(branch)
    if match and title_type(title) != match.group("type"):
        return [f"title type '{title_type(title)}' differs from branch prefix '{match.group('type')}'"]
    return []


def parse_numstat(raw):
    """Return {path: added lines} from `git diff --numstat -z --no-renames`; a binary file maps to None."""
    counts = {}
    for record in raw.split("\0"):
        if record:
            added, _, path = record.split("\t", 2)
            counts[path] = None if added == "-" else int(added)
    return counts


def line_count(blob):
    """Return the lines of blob by its own breaks, \\r\\n, \\r, or \\n; a last line without one counts. O(len(blob))."""
    breaks = sum(1 for _ in LINE_BREAK.finditer(blob))
    return breaks + (1 if blob and not blob.endswith((b"\n", b"\r")) else 0)


def is_product(path, size):
    """Tell whether path is a product path of the pull_requests.size table."""
    return keel_config.matches(path, size["product_paths"]) and not keel_config.matches(path, size.get("exclude", []))


def recount(added, records, blobs, size):
    """Return added with each product file that git reads as binary, or that holds a bare CR, recounted.

    Such a file is counted by line_count over its whole landed blob, which can only count more
    than the added lines. Other binary files keep None. O(bytes of the product blobs).
    """
    counts = dict(added)
    for record in records:
        if record.new_mode in REGULAR_MODES and is_product(record.path, size):
            blob = blobs.get(record.new_oid, b"")
            if counts.get(record.path) is None or BARE_CR.search(blob):
                counts[record.path] = line_count(blob)
    return counts


def size_problems(change, config, issue):
    """Return why the pull request has more product lines than the limit; SKIP when none is set."""
    size = config.get("pull_requests", {}).get("size")
    if size is None:
        return SKIP
    product = sum(count for path, count in change.added.items() if is_product(path, size))
    if product > size["limit"] and config.get("labels", {}).get("slice_plan") not in ticket_labels(issue):
        return [f"{product} product lines, limit {size['limit']}"]
    return []


def listing(paths):
    """Return paths joined by commas, cut at LISTED_PATHS with a count of the rest."""
    shown = ", ".join(paths[:LISTED_PATHS])
    return f"{shown} (+{len(paths) - LISTED_PATHS} more)" if len(paths) > LISTED_PATHS else shown


def rules_problems(change):
    """Return why the pull request changes rules paths together with other paths. O(P) for P paths."""
    rules = set(change.rules)
    other = [path for path in change.paths if path not in rules]
    if change.rules and other:
        return [f"changed rules paths [{listing(change.rules)}] together with other paths [{listing(other)}]"]
    return []


def escape(text):
    """Return a whole output line that stays one line and holds no `##[`; pass the final text, not a part of it.

    Control, format, surrogate, and line-separator characters become \\u escapes. So does the bracket
    of `##[`, which a GitHub Actions runner reads as the start of a command at any place in a line.
    """
    line = "".join(
        (f"\\u{ord(char):04x}" if ord(char) <= 0xFFFF else f"\\U{ord(char):08x}")
        if unicodedata.category(char) in ("Cc", "Cf", "Cs", "Zl", "Zp")
        else char
        for char in text
    )
    return line.replace("##[", "##\\u005b")


def format_line(name, result):
    """Return the PASS, FAIL, or SKIP line of one check; pull request text in it is escaped."""
    if result is SKIP:
        return f"SKIP {name}"
    return escape(f"FAIL {name}: {'; '.join(result)}") if result else f"PASS {name}"


def run_checks(title, body, branch, issue, config, change):
    """Run every check; return one line each."""
    refs = ticket_sections.ticket_refs(body)
    number = refs[0][1] if len(refs) == 1 else None
    results = [
        ("ticket-ref", ticket_ref_problems(refs, issue, config["project"]["owners"])),
        ("branch", branch_problems(branch, number, issue, config)),
        ("title", title_problems(title, branch, config)),
        ("size", size_problems(change, config, issue)),
        ("rules-alone", rules_problems(change)),
    ]
    return [format_line(name, result) for name, result in results]


def read_capped(path, cap, name):
    """Return the bytes of the file at path; raise InputError when it holds more than cap bytes."""
    with open(path, "rb") as file:
        data = file.read(cap + 1)
    if len(data) > cap:
        raise InputError(f"{name} is larger than {cap} bytes")
    return data


def checked_fields(title, body, branch):
    """Return (title, body, branch) after checking each is text within its cap; None stays None."""
    for name, value in (("title", title), ("body", body), ("branch", branch)):
        if value is not None and not isinstance(value, str):
            raise InputError(f"{name} is not text")
    if title is not None and len(title) > MAX_TITLE:
        raise InputError(f"title is longer than {MAX_TITLE} characters")
    if body is not None and len(body) > MAX_BODY:
        raise InputError(f"body is longer than {MAX_BODY} characters")
    if branch is not None and len(branch.encode("utf-8", "surrogatepass")) > MAX_BRANCH_BYTES:
        raise InputError(f"branch is longer than {MAX_BRANCH_BYTES} bytes")
    return title, body, branch


def read_file_text(path, name):
    """Return the text of an input file, or None when no path is given."""
    return None if path is None else read_capped(path, MAX_EVENT_BYTES, name).decode("utf-8")


def pull_request_fields(args):
    """Return (title, body, branch) from the event file or the three files; a missing one is None."""
    if args.event_path:
        pull_request = json.loads(read_capped(args.event_path, MAX_EVENT_BYTES, "event file"))["pull_request"]
        fields = pull_request["title"], pull_request.get("body") or "", pull_request["head"]["ref"]
    else:
        title, branch = (read_file_text(path, name) for path, name in ((args.title_file, "title"), (args.branch_file, "branch")))
        fields = (
            None if title is None else title.rstrip("\r\n"),
            read_file_text(args.body_file, "body"),
            None if branch is None else branch.rstrip("\r\n"),
        )
    return checked_fields(*fields)


def read_ticket(path):
    """Return the ticket JSON, or None when no file was given or it holds no JSON."""
    if path is None:
        return None
    data = read_capped(path, MAX_TICKET_BYTES, "ticket file")
    try:
        return json.loads(data)
    except ValueError:
        return None


def is_ticket(issue):
    """Tell whether issue has the shape `gh issue view --json body,labels` returns."""
    return (
        isinstance(issue, dict)
        and isinstance(issue.get("labels"), list)
        and "body" in issue
        and isinstance(issue["body"], (str, type(None)))
    )


def read_config(repo_dir, base):
    """Return the validated config at CONFIG_FILE in commit base, the full hash of the base.

    A base without the file is named apart, with the fix: the recorded base of a pull request
    opened before adoption predates the file until the branch is updated with its base branch.
    """
    label = f"{base}:{CONFIG_FILE}"
    try:
        listed = keel_config.git_bytes(repo_dir, "ls-tree", "--name-only", base, "--", CONFIG_FILE)
        data = keel_config.git_bytes(repo_dir, "show", label) if listed else None
    except keel_config.ChangeError as error:
        raise keel_config.ConfigError(f"{label}: cannot read: {error}") from error
    if data is None:
        raise keel_config.ConfigError(
            f"the base commit {base} has no {CONFIG_FILE}: a pull request opened before Keel was adopted "
            "is judged from that commit, so update the branch with its base branch and run the check again"
        )
    return keel_config.loads(data, label)


def read_change(repo_dir, base, head, config):
    """Read from git what a squash of head into base lands; base and head are full hashes."""
    tree = keel_config.squash_tree(repo_dir, base, head)
    records = keel_config.parse_raw(keel_config.diff(repo_dir, base, tree, "--raw", "--no-abbrev"))
    added = parse_numstat(keel_config.diff(repo_dir, base, tree, "--numstat"))
    size = config.get("pull_requests", {}).get("size")
    if size is not None:
        oids = [r.new_oid for r in records if r.new_mode in REGULAR_MODES and is_product(r.path, size)]
        added = recount(added, records, keel_config.read_blobs(repo_dir, oids), size)
    added = {path: count or 0 for path, count in added.items()}
    return Diff(added, [record.path for record in records], keel_config.rules_paths(repo_dir, base, head, config))


def parse_args(argv):
    """Parse the command line."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--event-path", help="GitHub pull_request event file")
    parser.add_argument("--title-file", help="file holding the pull request title")
    parser.add_argument("--body-file", help="file holding the pull request body")
    parser.add_argument("--branch-file", help="file holding the head branch name")
    parser.add_argument("--ticket-file", help="the referenced issue as GitHub REST JSON")
    parser.add_argument("--base", help="git revision the pull request merges into")
    parser.add_argument("--head", help="git revision of the pull request head")
    parser.add_argument("--repo-dir", default=".", help="the repository, default the current directory")
    parser.add_argument("--ticket-number", action="store_true", help="print the one ticket number and exit")
    parser.add_argument("--ticket-type", action="store_true", help="print the type of --ticket-file and exit")
    args = parser.parse_args(argv)
    if args.ticket_type and not args.ticket_file:
        parser.error("--ticket-type needs --ticket-file")
    if not (args.ticket_number or args.ticket_type) and not (args.base and args.head):
        parser.error("--base and --head are required")
    return args


def print_ticket_type(issue):
    """Print the type of the ticket JSON and return 0, or explain on stderr why it has none and return 1."""
    try:
        kind = ticket_type(issue)
        if kind not in check_commit_title.TYPES:
            raise TicketTypeError(f"unknown type '{kind}'" if kind else "the ticket has no type: label and no Type section")
    except TicketTypeError as error:
        print(escape(str(error)), file=sys.stderr)
        return 1
    print(kind)
    return 0


def require(**fields):
    """Raise InputError naming the inputs that are None."""
    missing = [name for name, value in fields.items() if value is None]
    if missing:
        raise InputError(f"missing {', '.join(missing)}: give --event-path or the matching --<name>-file")


def main(argv=None):
    """Run the checks; return the process exit code."""
    args = parse_args(argv)
    try:
        if args.ticket_type:
            issue = read_ticket(args.ticket_file)
            if not is_ticket(issue):
                raise InputError("the ticket file holds no ticket with a body and labels")
            return print_ticket_type(issue)
        title, body, branch = pull_request_fields(args)
        if args.ticket_number:
            require(body=body)
            numbers = ticket_sections.ticket_numbers(body)
            if len(numbers) != 1:
                print(f"found {len(numbers)} ticket references", file=sys.stderr)
                return 1
            print(numbers[0])
            return 0
        require(title=title, body=body, branch=branch)
        base = keel_config.commit_hash(args.repo_dir, args.base)
        head = keel_config.commit_hash(args.repo_dir, args.head)
        config = read_config(args.repo_dir, base)
        issue = read_ticket(args.ticket_file)
        change = read_change(args.repo_dir, base, head, config)
    except keel_config.ConfigError as error:
        print(escape(f"config error: {error}"), file=sys.stderr)
        return 2
    except (InputError, keel_config.ChangeError) as error:
        print(escape(f"input error: {error}"), file=sys.stderr)
        return 2
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(escape(f"input error: {error!r}"), file=sys.stderr)
        return 2
    lines = run_checks(title, body, branch, issue, config, change)
    print("\n".join(lines))
    return 1 if any(line.startswith("FAIL") for line in lines) else 0


if __name__ == "__main__":
    sys.exit(main())
