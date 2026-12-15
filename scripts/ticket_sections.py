"""The one table of required ticket sections, and the parser that checks a ticket body against it.

Public API (Python 3 standard library only; no config loader is imported, callers pass the
loaded config dict):

- COMMON, EXTRA: the table. SPEC sections 3.1 and 3.2. Nothing else in Keel keeps a copy.
- required_sections(ticket_type, config) -> list[str]
      Section names a ticket of this type must have: the 8 common ones in SPEC order, then the
      extras of the type. The type is matched ignoring case against the keys of
      config["tickets"]["types"]; any other value raises UnknownTypeError.
- parse(body, names=None) -> dict[str, str]
      Sections of a Markdown body. A heading at level 2 or 3 starts a section; matching ignores
      case, so keys are the casefolded heading text and values are the stripped text. Rules:
        * Text before the first heading is dropped.
        * A heading inside a fenced code block is content, not a heading.
        * A heading repeated in the body joins its texts with a blank line.
        * Level 1 and level 4+ headings are content.
        * With names (a set of casefolded names), a level 2 or 3 heading not in names is content
          of the open section, so a "### Slice 1" under "Acceptance criteria" does not end it.
- parse_type(text) -> str
      The ticket type written in a Type section: the first non-blank line without a trailing
      parenthesis ("rules (CI)" gives "rules"). A line that is only a parenthesis, such as
      "(feature)", is kept whole, so it is an unknown type and not a skipped one. Empty string when
      there is no text.
- is_blank(text) -> bool
      True for empty text, whitespace, and GitHub's "_No response_" placeholder.
- missing_sections(body, config) -> list[str]
      Required sections the body lacks or leaves blank, as table names in table order. A body with
      no usable Type is checked against the 8 common sections only, so "Type" is reported.
      Raises UnknownTypeError when the Type is not a configured type.

The order of the list returned by required_sections is the template order (SPEC 3.1), then the
extras in SPEC 3.2 order; the SPEC fixes the position of the common sections only.
"""

import re

COMMON = (
    "Type",
    "Goal",
    "Why",
    "Acceptance criteria",
    "Must not break",
    "Test first",
    "Out of scope",
    "Size estimate",
)

EXTRA = {
    "feature": ("Who uses it", "Usage example"),
    "bug": ("Steps to reproduce", "Expected", "Actual"),
    "docs": ("Which document", "Reader outcome"),
    "tidy-up": ("Behavior unchanged",),
    "rules": (),
    "test": ("Pinned behavior",),
    "perf": ("Benchmark", "Before and after"),
}

NO_RESPONSE = "_no response_"
KNOWN_NAMES = frozenset(
    name.casefold() for name in (*COMMON, *(n for names in EXTRA.values() for n in names))
)

_HEADING = re.compile(r"^ {0,3}#{2,3}[ \t]+(.+?)(?:[ \t]+#+)?[ \t]*$")
_FENCE_OPEN = re.compile(r"^ {0,3}(`{3,}|~{3,})")
_TRAILING_PAREN = re.compile(r"(?<=[^\s(])\s*\(.*\)$")


class UnknownTypeError(ValueError):
    """The ticket type is not one of the configured types."""


def required_sections(ticket_type, config):
    """Return the section names a ticket of ticket_type must have, in template order."""
    types = config["tickets"]["types"]
    wanted = ticket_type.casefold()
    for name in types:
        if name.casefold() == wanted:
            return [*COMMON, *EXTRA.get(wanted, ())]
    raise UnknownTypeError(f"unknown type {ticket_type!r}; valid types: {', '.join(types)}")


def is_blank(text):
    """Return True when text is empty, only whitespace, or the form placeholder."""
    stripped = text.strip()
    return not stripped or stripped.casefold() == NO_RESPONSE


def parse_type(text):
    """Return the ticket type named in a Type section, or an empty string."""
    for line in text.splitlines():
        line = line.strip()
        if line:
            return _TRAILING_PAREN.sub("", line).strip()
    return ""


def _closes_fence(line, fence):
    """Return True when line closes a code fence opened with the marker fence."""
    stripped = line.strip()
    return bool(stripped) and set(stripped) == {fence[0]} and len(stripped) >= len(fence)


def parse(body, names=None):
    """Return {casefolded heading: stripped text} for the level 2 and 3 sections of body."""
    chunks = []
    fence = None
    for line in body.splitlines():
        if fence:
            if _closes_fence(line, fence):
                fence = None
        elif opened := _FENCE_OPEN.match(line):
            fence = opened.group(1)
        elif (heading := _HEADING.match(line)) and (
            names is None or heading.group(1).strip().casefold() in names
        ):
            chunks.append((heading.group(1).strip().casefold(), []))
            continue
        if chunks:
            chunks[-1][1].append(line)
    sections = {}
    for key, lines in chunks:
        text = "\n".join(lines).strip()
        sections[key] = "\n\n".join(part for part in (sections.get(key, ""), text) if part)
    return sections


def missing_sections(body, config):
    """Return the required sections body lacks or leaves blank, in table order."""
    sections = parse(body, KNOWN_NAMES)
    type_text = sections.get("type", "")
    ticket_type = "" if is_blank(type_text) else parse_type(type_text)
    required = required_sections(ticket_type, config) if ticket_type else list(COMMON)
    return [name for name in required if is_blank(sections.get(name.casefold(), ""))]
