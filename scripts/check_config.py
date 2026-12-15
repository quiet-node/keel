#!/usr/bin/env python3
"""Check a project's .claude/keel.toml against schema/keel.schema.json.

Exit 0 when the file is valid. Exit 1 and print one "key: problem" line per
problem to stderr when it is not. With --json, a valid file is also printed to
stdout as JSON. The checks live in keel_config.py.
"""

import argparse
import json
import sys

import keel_config


def main(argv=None):
    """Run the checker; return the process exit code."""
    parser = argparse.ArgumentParser(description="Check a keel.toml against the Keel schema.")
    parser.add_argument("path", help="path of the keel.toml to check")
    parser.add_argument("--json", action="store_true", help="print a valid config as JSON")
    args = parser.parse_args(argv)
    try:
        config = keel_config.load_file(args.path)
        if args.json:
            print(json.dumps(config, indent=2, default=str))
    except keel_config.ConfigError as error:
        print(error, file=sys.stderr)
        return 1
    except Exception as error:  # any other failure is one line, never a traceback
        print(f"config error: {type(error).__name__}: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
