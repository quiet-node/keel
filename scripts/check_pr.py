#!/usr/bin/env python3
"""Check a pull request against the rules of SPEC section 4.2.

    check_pr.py INPUTS --base REV --head REV [--ticket-file F] [--base-tests F --head-tests F]
                [--config PATH] [--config-ref REF] [--repo-dir DIR]
    check_pr.py --ticket-number (--event-path E | --body-file F)
    check_pr.py --is-tidy-up (--event-path E | --branch-file F) --ticket-file F [--config-ref REF]

INPUTS is either --event-path E, a GitHub `pull_request` event file, or the three files
--title-file, --body-file, and --branch-file. Pull request text is read from files only, so a
caller never puts it in a command line. --ticket-file holds the referenced issue as the GitHub
REST API returns it (`gh api repos/<repo>/issues/<n>`). --base and --head are git revisions in
--repo-dir (default `.`); the pull request is the change from their merge base to head.

Each check prints one line, `PASS <id>` or `FAIL <id>: <reason>`, or `SKIP <id>` when it does not
apply. All checks run after a failure. Checks: ticket-ref (exactly one ticket, an issue written by
an owner), branch, title, size, harness-alone, tidy-up. The tidy-up check applies to a tidy-up
pull request and needs --base-tests and --head-tests, the output of `commands.test_list` at base
and at head; without them it is skipped.

The config is `--config` (default `.claude/keel.toml`) under --repo-dir. With --config-ref REF it
is read with `git show REF:<config>`, so a pull request cannot change the rules it is judged by;
CI passes the base commit. The config file named by --config is always a harness path.

--ticket-number prints the one ticket number the body names, so a caller can fetch the issue.
--is-tidy-up prints `true` or `false`: the ticket Type is tidy-up, or the branch prefix is the
commit type that tickets.types maps tidy-up to.

Exit 0 when no line is FAIL, 1 when any is, 2 when the config or an input is unusable.
Python 3 standard library only.
"""

import argparse
import json
import posixpath
import re
import shlex
import subprocess
import sys
import tempfile
import unicodedata
from dataclasses import dataclass
from pathlib import Path

import check_commit_title
import keel_config
import links
import ticket_sections

TICKET_REF = re.compile(r"\b(?:closes|part of)\s+#(\d+)\b", re.IGNORECASE | re.ASCII)
BRANCH = re.compile(r"(?P<type>[^/]+)/(?P<number>\d+)-(?P<slug>.+)", re.ASCII)
SLUG = re.compile(r"[a-z0-9-]+", re.ASCII)
DIFF_HEADER = re.compile(r"diff --git a/(.+) b/\1")
CONFIG_FILE = ".claude/keel.toml"


class InputError(Exception):
    """An input, a revision, or a git command that cannot be used."""


class Skip:
    """The result of a check that does not apply; reason may be empty."""

    def __init__(self, reason=""):
        self.reason = reason


@dataclass
class Diff:
    """What a pull request changes between base and head, and the test lists at both.

    links holds each changed path that is a symbolic link or a submodule at base or at head, and
    link_targets the (link, target) pairs of every symbolic link at base and at head.
    """

    repo_dir: str
    base: str
    head: str
    added: dict
    paths: list
    text: str
    base_tests: str | None = None
    head_tests: str | None = None
    links: frozenset = frozenset()
    link_targets: frozenset = frozenset()


def ticket_numbers(body):
    """Return the ticket numbers a body names with `Closes #n` or `Part of #n`, repeats included."""
    return [int(number) for number in TICKET_REF.findall(body)]


def author_of(issue, number):
    """Return the login that wrote issue number, or None when issue is not that readable issue."""
    if not isinstance(issue, dict) or issue.get("number") != number:
        return None
    user = issue.get("user")
    login = user.get("login") if isinstance(user, dict) else None
    return login if isinstance(login, str) and login else None


def ticket_ref_problems(numbers, issue, owners):
    """Return why the body does not name exactly one ticket written by an owner."""
    if len(numbers) != 1:
        return [f"found {len(numbers)} ticket references"]
    number = numbers[0]
    login = author_of(issue, number)
    if login is None:
        return [f"issue #{number} could not be read"]
    if "pull_request" in issue:
        return [f"#{number} is a pull request, not a ticket"]
    if login.casefold() not in {owner.casefold() for owner in owners}:
        return [f"issue #{number} is written by '{login}', not an owner"]
    return []


def branch_problems(branch, ticket_number, config):
    """Return why branch is not <type>/<n>-<slug> for the ticket; a grandfathered branch is exempt."""
    if branch in config.get("branches", {}).get("grandfathered", []):
        return []
    match = BRANCH.fullmatch(branch)
    if not match:
        return [f"branch '{branch}' is not <type>/<n>-<slug>"]
    kind, number, slug = match.group("type", "number", "slug")
    problems = []
    if kind not in config["commits"]["types"]:
        problems.append(f"branch type '{kind}' is not a commit type")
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
    commits = config["commits"]
    errors = check_commit_title.check_title(title, commits["types"], commits.get("scopes", []), False)
    if errors:
        return errors
    if branch in config.get("branches", {}).get("grandfathered", []):
        return []
    match = BRANCH.fullmatch(branch)
    if match and title_type(title) != match.group("type"):
        return [f"title type '{title_type(title)}' differs from branch prefix '{match.group('type')}'"]
    return []


def parse_numstat(raw):
    """Return {path: added lines} from `git diff --numstat -z --no-renames`; binary files add 0."""
    counts = {}
    for record in raw.split("\0"):
        if record:
            added, _, path = record.split("\t", 2)
            counts[path] = 0 if added == "-" else int(added)
    return counts


def ticket_labels(issue):
    """Return the label names of the ticket JSON."""
    labels = issue.get("labels") if isinstance(issue, dict) else None
    return {label.get("name") for label in labels or [] if isinstance(label, dict)}


def size_problems(change, config, issue):
    """Return why the pull request has more product lines than the limit; Skip when none is set."""
    size = config.get("pull_requests", {}).get("size")
    if size is None:
        return Skip()
    exclude = size.get("exclude", [])
    product = sum(
        count
        for path, count in change.added.items()
        if keel_config.matches(path, size["product_paths"]) and not keel_config.matches(path, exclude)
    )
    if product > size["limit"] and config.get("labels", {}).get("slice_plan") not in ticket_labels(issue):
        return [f"{product} product lines, limit {size['limit']}"]
    return []


def run_harness_command(change, command):
    """Run the project's harness check command with {base} and {head} filled in.

    Return (problems, printed): printed is the NUL-separated paths it wrote on stdout on exit 0 or 1,
    never read on any other exit. On a non-zero exit the problem lists those paths and keeps the lines
    of its stderr.
    """
    try:
        argv = [
            word.replace("{base}", change.base).replace("{head}", change.head)
            for word in shlex.split(command)
        ]
        result = subprocess.run(argv, cwd=change.repo_dir, capture_output=True, check=False)
    except (OSError, ValueError) as error:
        return [f"harness check command could not run: {getattr(error, 'strerror', None) or error}"], []
    paths = [path for path in result.stdout.decode("utf-8", "replace").split("\0") if path]
    printed = paths if result.returncode in (0, 1) else []
    if result.returncode == 0:
        return [], printed
    notes = [line.strip() for line in result.stderr.decode("utf-8", "replace").split("\n") if line.strip()]
    parts = ([f"harness paths [{', '.join(paths)}]"] if paths else []) + notes
    return [f"harness check command exited {result.returncode}" + (f": {' | '.join(parts)}" if parts else "")], printed


def harness_problems(change, config, config_path=CONFIG_FILE):
    """Return why the pull request mixes harness paths with other paths.

    The harness set is a union (SPEC section 4.2): config_path in any case, every symbolic link and
    submodule, the paths.harness globs, every path the check command prints, and every path at or
    under the target of a link whose own path is one of those. The command only adds paths.
    """
    settings = config.get("paths", {})
    command = settings.get("harness_check_command")
    patterns = settings.get("harness", [])
    problems, printed = run_harness_command(change, command) if command else ([], [])
    config_file = keel_config.fold(posixpath.normpath(config_path))

    def named(path):
        """Tell whether path is harness by its own name: the config file, a glob, or a printed path."""
        return keel_config.fold(path) == config_file or keel_config.matches(path, patterns) or path in printed

    try:
        behind = links.behind_harness_links(change.paths, change.link_targets, named)
    except links.TooManyNames as error:
        return [*problems, str(error)]
    harness = [path for path in change.paths if named(path) or path in change.links or path in behind]
    other = [path for path in change.paths if path not in harness]
    if harness and other:
        problems.append(
            f"changed harness paths [{', '.join(harness)}] together with other paths [{', '.join(other)}]"
        )
    return problems


def is_tidy_up(issue, branch, config):
    """Tell whether the ticket Type is tidy-up or the branch prefix maps to tidy-up."""
    mapped = config.get("tickets", {}).get("types", {}).get("tidy-up")
    match = BRANCH.fullmatch(branch)
    if mapped and match and match.group("type") == mapped:
        return True
    body = issue.get("body") if isinstance(issue, dict) else None
    text = ticket_sections.parse(body).get("type", "") if isinstance(body, str) else ""
    return not ticket_sections.is_blank(text) and ticket_sections.parse_type(text).casefold() == "tidy-up"


def names_in(text, regex):
    """Return the set of test names in a test list: the stripped lines the regex selects."""
    stripped = (line.strip() for line in text.splitlines())
    return {line for line in stripped if line and (regex is None or re.search(regex, line))}


def changed_lines(text):
    """Yield (file, line) for each added or removed line of a zero-context unified diff."""
    path, in_hunk = None, False
    for line in text.split("\n"):
        header = DIFF_HEADER.fullmatch(line)
        if header:
            path, in_hunk = header.group(1), False
        elif line.startswith("@@"):
            in_hunk = True
        elif in_hunk and line.startswith(("+", "-")):
            yield path, line.rstrip(" \t\r")


def tidy_up_problems(change, config):
    """Return why a tidy-up pull request changed a test name or an assertion line."""
    settings = config.get("tests", {})
    regex = settings.get("test_name_regex")
    base, head = names_in(change.base_tests, regex), names_in(change.head_tests, regex)
    problems = []
    if base != head:
        problems.append(
            f"test names differ: removed [{', '.join(sorted(base - head))}], "
            f"added [{', '.join(sorted(head - base))}]"
        )
    tokens = settings.get("assertions", [])
    problems += [
        f"changed assertion line: {path}: {line}"
        for path, line in changed_lines(change.text)
        if any(token in line for token in tokens)
    ]
    return problems


def tidy_up_result(change, issue, branch, config):
    """Return the tidy-up check result: Skip, or the list of problems."""
    if not is_tidy_up(issue, branch, config):
        return Skip()
    if change.base_tests is None or change.head_tests is None:
        return Skip("--base-tests and --head-tests not given")
    return tidy_up_problems(change, config)


def escape(text):
    """Replace control, format, surrogate, and line-separator characters with \\u escapes so text stays on one line."""
    return "".join(
        (f"\\u{ord(char):04x}" if ord(char) <= 0xFFFF else f"\\U{ord(char):08x}")
        if unicodedata.category(char) in ("Cc", "Cf", "Cs", "Zl", "Zp")
        else char
        for char in text
    )


def format_line(name, result):
    """Return the PASS, FAIL, or SKIP line of one check; pull request text in it is escaped."""
    if isinstance(result, Skip):
        return f"SKIP {name}: {escape(result.reason)}" if result.reason else f"SKIP {name}"
    return f"FAIL {name}: {escape('; '.join(result))}" if result else f"PASS {name}"


def run_checks(title, body, branch, issue, config, change=None, config_path=CONFIG_FILE):
    """Run every check; return one line each. Without change, the checks that need git are left out."""
    numbers = ticket_numbers(body)
    results = [
        ("ticket-ref", ticket_ref_problems(numbers, issue, config["project"]["owners"])),
        ("branch", branch_problems(branch, numbers[0] if len(numbers) == 1 else None, config)),
        ("title", title_problems(title, branch, config)),
    ]
    if change is not None:
        results += [
            ("size", size_problems(change, config, issue)),
            ("harness-alone", harness_problems(change, config, config_path)),
            ("tidy-up", tidy_up_result(change, issue, branch, config)),
        ]
    return [format_line(name, result) for name, result in results]


def read_config(repo_dir, path, ref):
    """Return the validated config at path in the working tree, or at path in commit ref."""
    if ref is None:
        config = keel_config.load_file(Path(repo_dir) / path)
    else:
        config = load_from_ref(repo_dir, path, ref)
    if not config.get("commits", {}).get("types"):
        raise keel_config.ConfigError("commits.types: missing; the pull request check needs it")
    try:
        re.compile(config.get("tests", {}).get("test_name_regex", ""))
    except re.error as error:
        raise keel_config.ConfigError(f"tests.test_name_regex: invalid regular expression: {error}") from error
    return config


def load_from_ref(repo_dir, path, ref):
    """Read path from commit ref with git show and validate it."""
    if ref.startswith("-"):
        raise keel_config.ConfigError(f"{ref}: not a git revision")
    shown = subprocess.run(
        ["git", "-C", repo_dir, "show", f"{ref}:{path}"],
        capture_output=True, text=True, encoding="utf-8", check=False,
    )  # fmt: skip
    if shown.returncode != 0:
        raise keel_config.ConfigError(f"{ref}:{path}: cannot read: {shown.stderr.strip()}")
    with tempfile.TemporaryDirectory() as tmp:
        copy = Path(tmp) / "keel.toml"
        copy.write_text(shown.stdout, encoding="utf-8")
        try:
            return keel_config.load_file(copy)
        except keel_config.ConfigError as error:
            raise keel_config.ConfigError(str(error).replace(str(copy), f"{ref}:{path}")) from error


def read_text(path):
    """Return the text of a file."""
    return Path(path).read_text(encoding="utf-8")


def read_optional(path):
    """Return the text of a file, or None when no path is given."""
    return None if path is None else read_text(path)


def read_line(path):
    """Return the one-line text of a file without its line end, or None when no path is given."""
    return None if path is None else read_text(path).rstrip("\r\n")


def pull_request_fields(args):
    """Return (title, body, branch) from the event file or the three files; a missing one is None."""
    if args.event_path:
        pull_request = json.loads(read_text(args.event_path))["pull_request"]
        return pull_request["title"], pull_request.get("body") or "", pull_request["head"]["ref"]
    return read_line(args.title_file), read_optional(args.body_file), read_line(args.branch_file)


def read_ticket(path):
    """Return the ticket JSON, or None when no file was given or it holds no JSON."""
    if path is None:
        return None
    try:
        return json.loads(read_text(path))
    except (OSError, ValueError):
        return None


def git_output(repo_dir, *args):
    """Run git in repo_dir and return its standard output."""
    result = subprocess.run(["git", "-C", repo_dir, *args], capture_output=True, check=False)
    if result.returncode != 0:
        raise InputError(f"git command failed: {result.stderr.decode('utf-8', 'replace').strip()}")
    return result.stdout.decode("utf-8", "replace")


def read_diff(repo_dir, base, head, base_tests=None, head_tests=None):
    """Read from git what the pull request changes: base...head, renames not followed, links marked."""
    for rev in (base, head):
        if rev.startswith("-"):
            raise InputError(f"{rev}: not a git revision")
    span = f"{base}...{head}"
    options = [
        "--no-renames", "--no-ext-diff", "--no-color", "--ignore-submodules=none", "--src-prefix=a/", "--dst-prefix=b/"
    ]
    added = parse_numstat(git_output(repo_dir, "diff", *options, "--numstat", "-z", span))
    try:
        paths, special = keel_config.read_raw_diff(git_output(repo_dir, "diff", *options, "--raw", "-z", span))
        targets = links.link_targets(repo_dir, base) | links.link_targets(repo_dir, head)
    except ValueError as error:
        raise InputError(f"git: {error}") from error
    text = git_output(repo_dir, "-c", "core.quotepath=off", "diff", *options, "-U0", span)
    return Diff(repo_dir, base, head, added, paths, text, base_tests, head_tests, frozenset(special), frozenset(targets))


def parse_args(argv):
    """Parse the command line."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--event-path", help="GitHub pull_request event file")
    parser.add_argument("--title-file", help="file holding the pull request title")
    parser.add_argument("--body-file", help="file holding the pull request body")
    parser.add_argument("--branch-file", help="file holding the head branch name")
    parser.add_argument("--ticket-file", help="the referenced issue as GitHub REST JSON")
    parser.add_argument("--base", help="git revision the pull request is based on")
    parser.add_argument("--head", help="git revision of the pull request head")
    parser.add_argument("--base-tests", help="test list at the base, for a tidy-up pull request")
    parser.add_argument("--head-tests", help="test list at the head, for a tidy-up pull request")
    parser.add_argument("--config", default=CONFIG_FILE, help="config path under the repository")
    parser.add_argument("--config-ref", help="read the config from this git revision")
    parser.add_argument("--repo-dir", default=".", help="the repository, default the current directory")
    parser.add_argument("--ticket-number", action="store_true", help="print the one ticket number and exit")
    parser.add_argument("--is-tidy-up", action="store_true", help="print true or false and exit")
    args = parser.parse_args(argv)
    if not (args.ticket_number or args.is_tidy_up) and not (args.base and args.head):
        parser.error("--base and --head are required")
    return args


def require(**fields):
    """Raise InputError naming the inputs that are None."""
    missing = [name for name, value in fields.items() if value is None]
    if missing:
        raise InputError(f"missing {', '.join(missing)}: give --event-path or the matching --<name>-file")


def main(argv=None):
    """Run the checks; return the process exit code."""
    args = parse_args(argv)
    try:
        title, body, branch = pull_request_fields(args)
        if args.ticket_number:
            require(body=body)
            numbers = ticket_numbers(body)
            if len(numbers) != 1:
                print(f"found {len(numbers)} ticket references", file=sys.stderr)
                return 1
            print(numbers[0])
            return 0
        config = read_config(args.repo_dir, args.config, args.config_ref)
        issue = read_ticket(args.ticket_file)
        if args.is_tidy_up:
            require(branch=branch)
            print("true" if is_tidy_up(issue, branch, config) else "false")
            return 0
        require(title=title, body=body, branch=branch)
        change = read_diff(
            args.repo_dir, args.base, args.head, read_optional(args.base_tests), read_optional(args.head_tests)
        )
    except keel_config.ConfigError as error:
        print(f"config error: {error}", file=sys.stderr)
        return 2
    except InputError as error:
        print(f"input error: {error}", file=sys.stderr)
        return 2
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(f"input error: {error!r}", file=sys.stderr)
        return 2
    lines = run_checks(title, body, branch, issue, config, change, args.config)
    print("\n".join(lines))
    return 1 if any(line.startswith("FAIL") for line in lines) else 0


if __name__ == "__main__":
    sys.exit(main())
