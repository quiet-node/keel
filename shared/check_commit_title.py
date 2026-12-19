#!/usr/bin/env python3
"""Check a Conventional Commits 1.0.0 title, or a whole commit message.

The allowed types are TYPES, the one list Keel keeps for tickets, branches, and commit titles.
Allowed scopes come from `commits.scopes` in `.claude/keel.toml` through keel_config.
Exit 0 when valid, 1 when invalid, 2 when the config or the message file cannot be read.
"""

import argparse
import os
import re
import sys
import unicodedata
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import keel_config  # noqa: E402

TYPES = ("feat", "fix", "docs", "refactor", "test", "perf", "chore")
TITLE_PATTERN = re.compile(r"^([^():!\s]+)(?:\(([^)]*)\))?(!)?:(.*)$")
SUFFIX_PATTERN = re.compile(r"\s\(#\d+\)$")
SIGNOFF_PATTERN = re.compile(r"^Signed-off-by: \S.* <[^<>\s]+@[^<>\s]+>$")


def _shown(text):
    """Return text with each control character or line separator written as <U+XXXX>.

    Error messages quote parts of the title or message, and a raw escape character there could
    rewrite what the terminal shows.
    """
    return "".join(
        f"<U+{ord(char):04X}>" if unicodedata.category(char) in ("Cc", "Zl", "Zp") else char for char in text
    )


def check_title(title, scopes, squash):
    """Return a list of error strings for `title`; empty when the title is valid.

    A control character or a Unicode line or paragraph separator is refused: git, a terminal, or
    GitHub may break the line there or act on it, so the title would not be the one line it seems.
    That error names each such character by code point, never as the raw character.
    """
    if "\n" in title or "\r" in title:
        return ["title error: the title must be one line"]
    errors = []
    controls = dict.fromkeys(
        f"U+{ord(char):04X}" for char in title if unicodedata.category(char) in ("Cc", "Zl", "Zp")
    )
    if controls:
        errors.append(
            f"title error: the title must not contain control characters or line separators: {', '.join(controls)}"
        )
    if any(char in title for char in '`$"\\'):
        errors.append('title error: the title must not contain ` $ " or \\: the shell would change it')
    if title != title.strip():
        errors.append("title error: the title has leading or trailing space")
    match = TITLE_PATTERN.match(title.strip())
    if not match:
        return errors + ["title error: expected '<type>(<scope>)!: <description>'"]
    kind, scope, _, rest = match.groups()
    if kind not in TYPES:
        errors.append(f"title error: type '{_shown(kind)}' is not allowed; allowed types: {', '.join(TYPES)}")
    if scope is not None:
        if not scope:
            errors.append("title error: the scope is empty")
        elif not scopes:
            errors.append(f"title error: scope '{_shown(scope)}' is not allowed; no scopes are configured")
        elif scope not in scopes:
            errors.append(f"title error: scope '{_shown(scope)}' is not allowed; allowed scopes: {', '.join(_shown(item) for item in scopes)}")
    if rest and not rest.startswith(" "):
        errors.append("title error: a space is required after the colon")
    elif rest[1:2].isspace():
        errors.append("title error: use exactly one space after the colon")
    description = rest.strip()
    if SUFFIX_PATTERN.search(" " + description):
        if not squash:
            errors.append("title error: the (#n) suffix is only allowed on squash titles")
        description = SUFFIX_PATTERN.sub("", " " + description).strip()
    if not description:
        errors.append("title error: the description is empty")
    return errors


def check_message(text, scopes, squash):
    """Return error strings for a whole commit message: a title, a blank line, sign-off lines."""
    lines = text.rstrip("\n").split("\n")
    errors = check_title(lines[0], scopes, squash)
    trailers = [line for line in lines[1:] if line.strip()]
    seen = set()
    for line in trailers:
        if line.startswith("Signed-off-by:"):
            if not SIGNOFF_PATTERN.match(line):
                errors.append("message error: Signed-off-by must have the form 'Name <email>'")
            elif line in seen:
                name = line[len("Signed-off-by: "):].rsplit(" <", 1)[0]
                errors.append(f"message error: duplicate Signed-off-by: {_shown(name)}")
            seen.add(line)
        else:
            errors.append("message error: a commit has no body")
            break
    if not any(line.startswith("Signed-off-by:") for line in trailers):
        errors.append("message error: missing Signed-off-by trailer")
    if len(lines) > 1 and lines[1].strip():
        errors.append("message error: a blank line must follow the title")
    return errors


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--title", help="a commit or pull request title")
    source.add_argument("--message-file", help="a file holding a whole commit message")
    parser.add_argument("--squash", action="store_true", help="allow the ' (#n)' suffix")
    parser.add_argument("--project-dir", default=os.environ.get("CLAUDE_PROJECT_DIR", "."))
    args = parser.parse_args(argv)
    try:
        config = keel_config.load(args.project_dir)
    except keel_config.ConfigError as error:
        print(error, file=sys.stderr)
        return 2
    scopes = config.get("commits", {}).get("scopes", [])
    if args.title is not None:
        errors = check_title(args.title, scopes, args.squash)
    else:
        try:
            text = Path(args.message_file).read_text()
        except (OSError, ValueError) as error:
            print(f"error: {args.message_file}: {error}", file=sys.stderr)
            return 2
        errors = check_message(text, scopes, args.squash)
    for error in errors:
        print(error, file=sys.stderr)
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
