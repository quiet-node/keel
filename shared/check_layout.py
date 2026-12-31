"""Check a ticket body or a pull request description against its layout.

check_layout.py --kind ticket|pr --body-file F
    Prints one line per problem: "missing: <Section>" for a required section that is absent or
    blank outside the folded Details, "visible part: <n> words, limit <m>", or
    "Details: <n> words, limit <m>". Exit 1 on any problem, 0 on none. Exit 2 means a usage error,
    which argparse reports with a usage line, or an input error, reported as one "error:" line on
    stderr: an unreadable input file, or one longer than MAX_BODY_CHARS.

A word is a run of characters between blanks that holds a letter or a digit, counted on the text as
GitHub shows it, code and headings included. Text in Details under the "Required answers" heading is
not counted. A pull request body with no level 2 or 3 heading, no Details, at most SMALL_PR_LIMIT
words, and some text besides its ticket reference is a small pull request and needs no sections.
The layouts and the limits are in ticket_sections. Python 3 standard library only.
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import ticket_sections  # noqa: E402

MAX_BODY_CHARS = 65536  # GitHub's limit for an issue or pull request body


def word_count(markdown):
    """Return the number of words markdown shows. O(n)."""
    return sum(any(char.isalnum() for char in token) for token in ticket_sections.shown(markdown).split())


def problems(kind, body):
    """Return the printable problems of a body of kind "ticket" or "pr"; an empty list means none."""
    visible, blocks = ticket_sections.split_details(body)
    words = word_count(visible)
    if (
        kind == "pr"
        and not "".join(blocks).strip()
        and not ticket_sections.parse(body)
        and words <= ticket_sections.SMALL_PR_LIMIT
        and word_count(ticket_sections.TICKET_REF.sub("", visible))
    ):
        return []
    layout = ticket_sections.LAYOUTS[kind]
    sections = ticket_sections.parse(visible, {name.casefold() for name, _, _ in layout})
    found = [
        f"missing: {name}"
        for name, required, _ in layout
        if required and ticket_sections.is_blank(sections.get(name.casefold(), ""))
    ]
    folded = sum(word_count(ticket_sections.without_required_answers(block)) for block in blocks)
    for part, count, limit in (
        ("visible part", words, ticket_sections.WORD_LIMIT),
        ("Details", folded, ticket_sections.DETAILS_LIMIT),
    ):
        if count > limit:
            found.append(f"{part}: {count} words, limit {limit}")
    return found


def main(argv=None):
    """Run the check; return the process exit code."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--kind", required=True, choices=sorted(ticket_sections.LAYOUTS), help="which layout")
    parser.add_argument("--body-file", required=True, help="file holding the body")
    args = parser.parse_args(argv)
    try:
        with open(args.body_file, encoding="utf-8") as handle:
            body = handle.read(MAX_BODY_CHARS + 1)
    except (OSError, ValueError) as err:
        print(f"error: {args.body_file}: {err}", file=sys.stderr)
        return 2
    if len(body) > MAX_BODY_CHARS:
        print(f"error: {args.body_file}: longer than {MAX_BODY_CHARS} characters", file=sys.stderr)
        return 2
    found = problems(args.kind, body)
    if found:
        print("\n".join(found))
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
