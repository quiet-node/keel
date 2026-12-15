#!/usr/bin/env python3
"""Check a pull request against the rules of SPEC section 4.2.

    check_pr.py INPUTS [--ticket-file F] [--config PATH] [--config-ref REF] [--repo-dir DIR]
    check_pr.py --ticket-number (--event-path E | --body-file F)

INPUTS is either --event-path E, a GitHub `pull_request` event file, or the three files
--title-file, --body-file, and --branch-file. Pull request text is read from files only, so a
caller never puts it in a command line. --ticket-file holds the referenced issue as the GitHub
REST API returns it (`gh api repos/<repo>/issues/<n>`).

Each check prints one line, `PASS <id>` or `FAIL <id>: <reason>`. All checks run after a failure.
Checks: ticket-ref (exactly one ticket, written by an owner), branch, title.

The config is `--config` (default `.claude/keel.toml`) under --repo-dir (default `.`). With
--config-ref REF it is read with `git show REF:<config>`, so a pull request cannot change the
rules it is judged by; CI passes the base commit.

--ticket-number prints the one ticket number the body names, so a caller can fetch the issue.

Exit 0 when every line is PASS, 1 when any is FAIL, 2 when the config or an input is unusable.
Python 3 standard library only.
"""

import argparse
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import check_commit_title
import keel_config

TICKET_REF = re.compile(r"\b(?:closes|part of)\s+#(\d+)\b", re.IGNORECASE | re.ASCII)
BRANCH = re.compile(r"(?P<type>[^/]+)/(?P<number>\d+)-(?P<slug>.+)", re.ASCII)
SLUG = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*", re.ASCII)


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


def run_checks(title, body, branch, issue, config):
    """Run every check; return one PASS or FAIL line each."""
    numbers = ticket_numbers(body)
    results = (
        ("ticket-ref", ticket_ref_problems(numbers, issue, config["project"]["owners"])),
        ("branch", branch_problems(branch, numbers[0] if len(numbers) == 1 else None, config)),
        ("title", title_problems(title, branch, config)),
    )
    return [f"FAIL {name}: {'; '.join(problems)}" if problems else f"PASS {name}" for name, problems in results]


def read_config(repo_dir, path, ref):
    """Return the validated config at path in the working tree, or at path in commit ref."""
    if ref is None:
        config = keel_config.load_file(Path(repo_dir) / path)
    else:
        config = load_from_ref(repo_dir, path, ref)
    if not config.get("commits", {}).get("types"):
        raise keel_config.ConfigError("commits.types: missing; the pull request check needs it")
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


def read_body(args):
    """Return the pull request body from the event file or the body file."""
    if args.event_path:
        return json.loads(read_text(args.event_path))["pull_request"].get("body") or ""
    if args.body_file:
        return read_text(args.body_file)
    raise ValueError("give --event-path or --body-file")


def read_title_and_branch(args):
    """Return (title, branch) from the event file or the title and branch files."""
    if args.event_path:
        pull_request = json.loads(read_text(args.event_path))["pull_request"]
        return pull_request["title"], pull_request["head"]["ref"]
    if args.title_file and args.branch_file:
        return read_text(args.title_file).rstrip("\r\n"), read_text(args.branch_file).rstrip("\r\n")
    raise ValueError("give --event-path, or --title-file, --body-file, and --branch-file")


def read_ticket(path):
    """Return the ticket JSON, or None when no file was given or it holds no JSON."""
    if path is None:
        return None
    try:
        return json.loads(read_text(path))
    except (OSError, ValueError):
        return None


def parse_args(argv):
    """Parse the command line."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--event-path", help="GitHub pull_request event file")
    parser.add_argument("--title-file", help="file holding the pull request title")
    parser.add_argument("--body-file", help="file holding the pull request body")
    parser.add_argument("--branch-file", help="file holding the head branch name")
    parser.add_argument("--ticket-file", help="the referenced issue as GitHub REST JSON")
    parser.add_argument("--config", default=".claude/keel.toml", help="config path under the repository")
    parser.add_argument("--config-ref", help="read the config from this git revision")
    parser.add_argument("--repo-dir", default=".", help="the repository, default the current directory")
    parser.add_argument("--ticket-number", action="store_true", help="print the one ticket number and exit")
    return parser.parse_args(argv)


def main(argv=None):
    """Run the checks; return the process exit code."""
    args = parse_args(argv)
    try:
        body = read_body(args)
        if args.ticket_number:
            numbers = ticket_numbers(body)
            if len(numbers) != 1:
                print(f"found {len(numbers)} ticket references", file=sys.stderr)
                return 1
            print(numbers[0])
            return 0
        title, branch = read_title_and_branch(args)
        config = read_config(args.repo_dir, args.config, args.config_ref)
        issue = read_ticket(args.ticket_file)
    except keel_config.ConfigError as error:
        print(f"config error: {error}", file=sys.stderr)
        return 2
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(f"input error: {error!r}", file=sys.stderr)
        return 2
    lines = run_checks(title, body, branch, issue, config)
    print("\n".join(lines))
    return 1 if any(line.startswith("FAIL") for line in lines) else 0


if __name__ == "__main__":
    sys.exit(main())
