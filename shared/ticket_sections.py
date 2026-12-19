"""The one table of required ticket sections, and the parser that checks a ticket body against it.

Public API (Python 3 standard library only; no config is read):

- COMMON, EXTRA: the table. Nothing else in Keel keeps a copy.
- TYPES: the one list of types, owned by check_commit_title and re-exported here. EXTRA has one
  key per type, in the same order.
- required_sections(ticket_type) -> list[str]
      Section names a ticket of this type must have: the 6 common ones in table order, then the
      extras of the type. The type is matched ignoring case against TYPES; any other value
      raises UnknownTypeError.
- parse(body, names=None) -> dict[str, str]
      Sections of a Markdown body. A heading at level 2 or 3 starts a section; matching ignores
      case, so keys are the casefolded heading text and values are the stripped text. Rules:
        * Text before the first heading is dropped.
        * A heading inside a fenced code block is content, not a heading. A closing fence has at
          most 3 spaces of indent, as in CommonMark.
        * A heading inside an HTML comment block is content, as GitHub never renders it. The
          block opens on a line that starts with <!-- after at most 3 spaces, outside a fence,
          and ends on the first line, that one included, holding -->.
        * Lines end at \n, \r or \r\n only, as on GitHub: other Unicode line separators do not
          start a heading.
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
- missing_sections(body) -> list[str]
      Required sections the body lacks or leaves blank, as table names in table order. HTML
      comments are removed before a section is judged blank, as GitHub never renders them. A body with
      no usable Type is checked against the 6 common sections only, so "Type" is reported.
      Raises UnknownTypeError when the Type is not in TYPES.
- ticket_refs(body) -> list[tuple[str | None, int]]
      (repository or None, number) for each ticket reference in a pull request body, repeats
      included. A reference is any phrase GitHub closes an issue with, or Keel's "Part of", before
      #n, owner/name#n, or an issue URL. The one copy of this rule: pr-check and review read it.
- ticket_numbers(body) -> list[int]
      The numbers of ticket_refs(body).

The order of the list returned by required_sections is the template order of COMMON, then the
extras of the type in EXTRA order.
"""

import re

from check_commit_title import TYPES

COMMON = (
    "Type",
    "Goal",
    "Why",
    "Acceptance criteria",
    "Out of scope",
    "Size estimate",
)

EXTRA = {
    "feat": ("Who uses it", "Usage example"),
    "fix": ("Steps to reproduce", "Expected", "Actual"),
    "docs": ("Which document", "Reader outcome"),
    "refactor": ("Behavior unchanged",),
    "test": ("Pinned behavior",),
    "perf": ("Benchmark", "Before and after"),
    "chore": (),
}

NO_RESPONSE = "_no response_"

# Every phrase GitHub closes an issue with, plus Keel's `Part of`; a repository-qualified form
# or issue URL counts too, so no reference closes a ticket a check did not read.
TICKET_REF = re.compile(
    r"\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?|part\s+of)\s*(?::\s*)?"
    r"(?:https://github\.com/([\w.-]+/[\w.-]+)/issues/|([\w.-]+/[\w.-]+)?#)(\d{1,9})\b",
    re.IGNORECASE | re.ASCII,
)
KNOWN_NAMES = frozenset(
    name.casefold() for name in (*COMMON, *(n for names in EXTRA.values() for n in names))
)

_HEADING = re.compile(r"^ {0,3}#{2,3}[ \t]+(.+?)(?:[ \t]+#+)?[ \t]*$")
# A backtick fence's info string holds no backtick (CommonMark 4.5), so "```a```" is inline code.
_FENCE_OPEN = re.compile(r"^ {0,3}(`{3,}(?=[^`]*$)|~{3,})")
# A closing fence has at most 3 spaces of indent and nothing after the marker but blanks.
_FENCE_CLOSE = re.compile(r"^ {0,3}(`{3,}|~{3,})[ \t]*$")
_COMMENT_OPEN = re.compile(r"^ {0,3}<!--")
# An HTML comment, or one left open to the end of the text.
_COMMENT = re.compile(r"<!--.*?(?:-->|\Z)", re.DOTALL)
# GitHub ends a line at \n, \r or \r\n only; str.splitlines also splits on \x0b, \x85, \u2028 and more.
_LINE_BREAK = re.compile(r"\r\n|\r|\n")
_TRAILING_PAREN = re.compile(r"(?<=[^\s(])\s*\(.*\)$")


class UnknownTypeError(ValueError):
    """The ticket type is not one of TYPES."""


def required_sections(ticket_type):
    """Return the section names a ticket of ticket_type must have, in template order."""
    wanted = ticket_type.casefold()
    if wanted not in EXTRA:
        raise UnknownTypeError(f"unknown type {ticket_type!r}; valid types: {', '.join(TYPES)}")
    return [*COMMON, *EXTRA[wanted]]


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
    closing = _FENCE_CLOSE.match(line)
    return bool(closing) and closing.group(1)[0] == fence[0] and len(closing.group(1)) >= len(fence)


def parse(body, names=None):
    """Return {casefolded heading: stripped text} for the level 2 and 3 sections of body."""
    chunks = []
    fence = None
    comment = False
    for line in _LINE_BREAK.split(body):
        if fence:
            if _closes_fence(line, fence):
                fence = None
        elif comment or _COMMENT_OPEN.match(line):
            comment = "-->" not in line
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


def missing_sections(body):
    """Return the required sections body lacks or leaves blank, in table order."""
    sections = {key: _COMMENT.sub("", text) for key, text in parse(body, KNOWN_NAMES).items()}
    type_text = sections.get("type", "")
    ticket_type = "" if is_blank(type_text) else parse_type(type_text)
    required = required_sections(ticket_type) if ticket_type else list(COMMON)
    return [name for name in required if is_blank(sections.get(name.casefold(), ""))]


def ticket_refs(body):
    """Return (repository or None, number) for each ticket reference in body, repeats included. O(n)."""
    return [(url_repo or repo or None, int(number)) for url_repo, repo, number in TICKET_REF.findall(body)]


def ticket_numbers(body):
    """Return the ticket numbers body references, repeats included."""
    return [number for _, number in ticket_refs(body)]
