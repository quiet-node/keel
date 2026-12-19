"""Check a ticket body against the section table.

check_ticket.py --body-file F --config C
    Prints one "missing: <Section>" line per required section that is absent or blank, or
    "unknown type '<x>'; valid types: ..." when the Type is not configured. Exit 1 on any
    problem, 0 on a complete body.

C is the path of the project's keel.toml; the config comes from keel_config.load_file. Exit 2
means a usage, input, or config error, reported as one "error:" or "config error:" line on stderr:
an unreadable input file, an invalid config, or a config without the section this script needs
(tickets.types). Python 3 standard library only.
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "shared"))  # the shared modules live in shared/, beside skills/

import keel_config  # noqa: E402
import ticket_sections  # noqa: E402


def require(config, *keys):
    """Raise ConfigError naming the first key of the path that config lacks."""
    node = config
    for number, key in enumerate(keys):
        if not isinstance(node, dict) or key not in node:
            raise keel_config.ConfigError(f"{'.'.join(keys[: number + 1])}: missing, this check needs it")
        node = node[key]


def problems(body, config):
    """Return the printable problems of a ticket body; an empty list means it is complete."""
    try:
        missing = ticket_sections.missing_sections(body, config)
    except ticket_sections.UnknownTypeError as err:
        return [str(err)]
    return [f"missing: {name}" for name in missing]


def main(argv=None):
    """Run the check; return the process exit code."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--body-file", required=True, help="file holding the ticket body")
    parser.add_argument("--config", required=True, help="path of the project's keel.toml")
    args = parser.parse_args(argv)
    try:
        config = keel_config.load_file(args.config)
        require(config, "tickets", "types")
    except keel_config.ConfigError as err:
        print(f"config error: {err}", file=sys.stderr)
        return 2
    try:
        body = Path(args.body_file).read_text(encoding="utf-8")
    except (OSError, ValueError) as err:
        print(f"error: {args.body_file}: {err}", file=sys.stderr)
        return 2
    found = problems(body, config)
    if found:
        print("\n".join(found))
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
