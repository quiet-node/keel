"""Check a ticket body against the section table.

check_ticket.py --body-file F
    Prints one "missing: <Section>" line per required section that is absent or blank, or
    "unknown type '<x>'; valid types: ..." when the Type is not one of the types. Exit 1 on any
    problem, 0 on a complete body. Exit 2 means a usage error, which argparse reports with a usage
    line, or an input error, reported as one "error:" line on stderr: an unreadable input file, or
    one longer than MAX_BODY_CHARS. Python 3 standard library only.
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "shared"))  # the shared modules live in shared/, beside skills/

import ticket_sections  # noqa: E402

MAX_BODY_CHARS = 65536  # GitHub's limit for an issue body


def problems(body):
    """Return the printable problems of a ticket body; an empty list means it is complete."""
    try:
        missing = ticket_sections.missing_sections(body)
    except ticket_sections.UnknownTypeError as err:
        return [str(err)]
    return [f"missing: {name}" for name in missing]


def main(argv=None):
    """Run the check; return the process exit code."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--body-file", required=True, help="file holding the ticket body")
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
    found = problems(body)
    if found:
        print("\n".join(found))
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
