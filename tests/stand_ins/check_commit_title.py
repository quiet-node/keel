"""Test stand-in for scripts/check_commit_title.py of #12, until #12 merges.

The tests append this directory to sys.path after scripts/, so the real module wins as soon as
it is present. Only the signature and the "title error: ..." message form of check_title are
copied; the wording is not part of what the tests rely on. Delete this directory when #12 is in.
"""

import re

_TITLE = re.compile(r"^([^():!\s]+)(?:\(([^)]*)\))?(!)?: (\S.*)$")


def check_title(title, types, scopes, squash):
    """Return a list of error strings for title; empty when the title is valid."""
    match = _TITLE.match(title)
    if not match:
        return ["title error: expected '<type>(<scope>)!: <description>'"]
    kind, scope = match.group(1), match.group(2)
    errors = []
    if kind not in types:
        errors.append(f"title error: type '{kind}' is not allowed; allowed types: {', '.join(types)}")
    if scope is not None and scope not in scopes:
        errors.append(f"title error: scope '{scope}' is not allowed")
    return errors
