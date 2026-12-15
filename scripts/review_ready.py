#!/usr/bin/env python3
"""Tell whether a pull request is ready for a round of Keel review (SPEC section 6.1).

Stub: every pull request is ready, as before this check existed.
"""

import argparse
import json
import sys


class ReadyError(Exception):
    """A pull request that is not ready (code 1), or an input problem (code 2)."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def ready(config, check_runs, ticket, link, labels, comments, commits):
    """Return the trial the round records; stub: always ready, with no trial."""
    return {"trial": None}


def main(argv=None):
    """Print the readiness verdict; return the process exit code."""
    parser = argparse.ArgumentParser(description="Tell whether a pull request is ready for review.")
    for flag in ("--config", "--check-runs-file", "--ticket", "--labels-file", "--comments-file", "--commits-file"):
        parser.add_argument(flag, required=True)
    parser.add_argument("--link", required=True, choices=("Closes", "Part of"))
    parser.parse_args(argv)
    print(json.dumps(ready(None, None, None, None, None, None, None)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
