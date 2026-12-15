"""Test stand-in for scripts/ticket_sections.py of #14, until #14 merges.

The tests append this directory to sys.path after scripts/, so the real module wins as soon as
it is present. Only parse(body), parse_type(text), and is_blank(text) are copied in shape: level 2
and 3 headings start sections, keys are casefolded heading text, values are stripped text. Delete
this file when #14 is in.
"""

import re

_HEADING = re.compile(r"^ {0,3}#{2,3}[ \t]+(.+?)[ \t]*$")


def is_blank(text):
    """Return True when text is empty, only whitespace, or the form placeholder."""
    return not text.strip() or text.strip().casefold() == "_no response_"


def parse_type(text):
    """Return the first non-blank line of a Type section, without a trailing parenthesis."""
    for line in text.splitlines():
        if line.strip():
            return re.sub(r"\s*\(.*\)$", "", line.strip()).strip()
    return ""


def parse(body, names=None):
    """Return {casefolded heading: stripped text} for the level 2 and 3 sections of body."""
    sections, key, lines = {}, None, []
    for line in body.splitlines():
        heading = _HEADING.match(line)
        if heading:
            if key is not None:
                sections[key] = "\n".join(lines).strip()
            key, lines = heading.group(1).strip().casefold(), []
        elif key is not None:
            lines.append(line)
    if key is not None:
        sections[key] = "\n".join(lines).strip()
    return sections
