"""The one table of the ticket and pull request layouts, and the parser that reads a body by it.

Public API (Python 3 standard library only; no config is read):

- WORDING, LAYOUTS: the wording rules and the two layouts. Nothing else in Keel keeps a copy.
      LAYOUTS maps "ticket" and "pr" to (section name, required, when it is written) rows in the
      order the sections are written.
- WORD_LIMIT, DETAILS_LIMIT: the words allowed in the visible part and in the folded Details.
- REQUIRED_ANSWERS: the one heading in Details whose text is not counted.
- SMALL_PR_LIMIT: the most words of a pull request body that has no sections at all.
- parse(body, names=None) -> dict[str, str]
      Sections of a Markdown body. A heading at level 2 or 3 starts a section; matching ignores
      case, so keys are the casefolded heading text and values are the stripped text as GitHub
      shows it. Rules:
        * A leading byte order mark (U+FEFF) is dropped, as GitHub drops it.
        * Text before the first heading is dropped.
        * A heading inside a fenced code block is content, not a heading. A closing fence has at
          most 3 spaces of indent, as in CommonMark.
        * A heading inside an HTML comment block is not a heading, as GitHub never renders it. The
          block opens on a line that starts with <!-- after at most 3 spaces, outside a fence,
          and ends on the first line, that one included, holding -->.
        * HTML comments are removed from the text, as GitHub never renders them, except in code:
          a fenced block, or a line indented 4 columns (a tab counts to the next multiple of 4)
          that does not continue a paragraph. Lists and lazy continuation lines are not modelled.
        * Lines end at \n, \r or \r\n only, as on GitHub: other Unicode line separators do not
          start a heading.
        * A heading repeated in the body joins its texts with a blank line.
        * Level 1 and level 4+ headings are content.
        * With names (a set of casefolded names), a level 2 or 3 heading not in names is content
          of the open section, so a "### Slice 1" under "Acceptance criteria" does not end it.
- shown(body) -> str
      The whole body as GitHub shows it: HTML comments outside code are removed.
- split_details(body) -> tuple[str, list[str]]
      (visible, blocks) Markdown: the lines outside <details> blocks, and one text per block. The tag
      lines are in neither, and a summary is dropped only when its </summary> is found. A block opens on a line that starts with <details and ends
      at a </details> anywhere on a line, both outside code (inline code too) and comments. The
      text after that tag is outside the block. An unclosed block runs to the end of the body,
      as GitHub folds it.
- without_required_answers(details) -> str
      details without the REQUIRED_ANSWERS heading and the text under it, up to the next heading
      of the same or a higher level: written with # marks, underlined with = or -, or an HTML
      <h1> to <h6> tag at the start of a line.
- parse_type(text) -> str
      The ticket type written in a Type section: the first non-blank line, lines ending as in
      parse, without a trailing parenthesis ("rules (CI)" gives "rules"). A line that is only a
      parenthesis, such as "(feature)", is kept whole, so it is an unknown type and not a skipped
      one. Empty string when there is no text.
- is_blank(text) -> bool
      True for empty text, whitespace, and GitHub's "_No response_" placeholder.
- ticket_refs(body) -> list[tuple[str | None, int]]
      (repository or None, number) for each ticket reference in a pull request body, repeats
      included, Details too. A reference is any phrase GitHub closes an issue with, or Keel's
      "Part of", before #n, owner/name#n, or an issue URL. The one copy of this rule: pr-check and
      review read it.
- ticket_numbers(body) -> list[int]
      The numbers of ticket_refs(body).
"""

import re
from itertools import groupby

WORDING = (
    "Write for a reader who has never seen the project: how it works, what goes wrong, what happens now.",
    'Plain words, short sentences, neutral voice. No "I", "we" or "you".',
    "Put first what a person needs. Leave an optional section out when it has nothing to say.",
    "Details holds only what an agent cannot find in the code or the ticket.",
)

LAYOUTS = {
    "ticket": (
        ("Decision needed", False, "Only when work waits on the owner. It comes first."),
        ("Background", False, "Only when a newcomer would be lost."),
        ("Problem", True, "Always, with a concrete example or a small table when it helps. For a feature, what people cannot do today."),
        ("Acceptance criteria", True, "Always, a short checklist."),
        ("Out of scope", False, "Only when someone might expect it."),
    ),
    "pr": (
        ("Background", False, "Only when a newcomer would be lost."),
        ("Problem", True, "Always, with an example when it helps."),
        ("What changed", True, "Always, a list that says what each change means."),
        ("Known limit", False, "Only when there is one."),
    ),
}

WORD_LIMIT = 250
DETAILS_LIMIT = 150
SMALL_PR_LIMIT = 60
REQUIRED_ANSWERS = "Required answers"

NO_RESPONSE = "_no response_"

# Every phrase GitHub closes an issue with, plus Keel's `Part of`; a repository-qualified form
# or issue URL counts too, so no reference closes a ticket a check did not read.
TICKET_REF = re.compile(
    r"\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?|part\s+of)\s*(?::\s*)?"
    r"(?:https://github\.com/([\w.-]+/[\w.-]+)/issues/|([\w.-]+/[\w.-]+)?#)(\d{1,9})\b",
    re.IGNORECASE | re.ASCII,
)

# The closing hashes are cut by _heading_key: a lazy group before them backtracks quadratically.
_HEADING = re.compile(r" {0,3}#{2,3}[ \t]+(.*)")
# An indented code line has 4 columns of indent; a tab moves to the next multiple of 4.
_INDENTED_CODE = re.compile(r" {4}| {0,3}\t")
# A backtick fence's info string holds no backtick (CommonMark 4.5), so "```a```" is inline code.
_FENCE_OPEN = re.compile(r"^ {0,3}(`{3,}(?=[^`]*$)|~{3,})")
# A closing fence has at most 3 spaces of indent and nothing after the marker but blanks.
_FENCE_CLOSE = re.compile(r"^ {0,3}(`{3,}|~{3,})[ \t]*$")
_COMMENT_OPEN = re.compile(r"^ {0,3}<!--")
# An HTML block comment: from a line that starts with <!-- to the end marker or the end of the text.
_BLOCK_COMMENT = re.compile(r"<!--.*?(?:-->|\Z)", re.DOTALL)
# A blank line ends a paragraph.
_PARAGRAPH_BREAK = re.compile(r"(\n[ \t]*\n)")
# GitHub ends a line at \n, \r or \r\n only; str.splitlines also splits on \x0b, \x85, \u2028 and more.
_LINE_BREAK = re.compile(r"\r\n|\r|\n")
_SUMMARY_END = re.compile(r"</summary>", re.IGNORECASE)
# A run of backticks, or the tag that ends a folded block.
_TICKS_OR_DETAILS_END = re.compile(r"(`+)|</details>", re.IGNORECASE)
# A heading written with # marks or as an HTML tag, of any level, and the underline that makes the paragraph above it one.
_ANY_HEADING = re.compile(r" {0,3}(?:(#{1,6})(?:[ \t]|$)|<[hH]([1-6])(?=[ \t/>]|$))")
_SETEXT_UNDERLINE = re.compile(r" {0,3}(=+|-+)[ \t]*$")
_TRAILING_PAREN = re.compile(r"(?<=[^\s(])\s*\(.*\)$")


def is_blank(text):
    """Return True when text is empty, only whitespace, or the form placeholder."""
    stripped = text.strip()
    return not stripped or stripped.casefold() == NO_RESPONSE


def parse_type(text):
    """Return the ticket type named in a Type section, or an empty string.

    Lines end as parse ends them, so a character GitHub keeps inside a line, such as U+0085, cannot
    cut a type out of the text GitHub shows.
    """
    for line in _LINE_BREAK.split(text):
        line = line.strip()
        if line:
            return _TRAILING_PAREN.sub("", line).strip()
    return ""


def _closes_fence(line, fence):
    """Return True when line closes a code fence opened with the marker fence."""
    closing = _FENCE_CLOSE.match(line)
    return bool(closing) and closing.group(1)[0] == fence[0] and len(closing.group(1)) >= len(fence)


def _heading_key(line):
    """Return the casefolded text of a level 2 or 3 heading line, or None for any other line.

    The closing hashes are cut with string methods, so the time is linear in the line however
    many blanks it holds.
    """
    heading = _HEADING.match(line)
    if not heading:
        return None
    text = heading.group(1).rstrip(" \t")
    bare = text.rstrip("#")
    if bare != text and (not bare or bare[-1] in " \t"):
        text = bare
    return text.strip().casefold()


def _without_inline_comments(paragraph):
    """Return paragraph without the inline HTML comments that close in it. O(n).

    An opener with no end marker after it hides nothing, and neither can any later opener, so
    the scan stops there instead of searching to the end once per opener.
    """
    kept = []
    start = 0
    while (opened := paragraph.find("<!--", start)) != -1:
        closed = paragraph.find("-->", opened + 4)
        if closed == -1:
            break
        kept.append(paragraph[start:opened])
        start = closed + 3
    kept.append(paragraph[start:])
    return "".join(kept)


def _shown_text(lines):
    """Return the text of (line, kind) pairs as GitHub shows it.

    kind is "code", "block" or "prose". Code lines are kept as written, as GitHub shows a
    comment there as text. A block comment is removed whole, to its end marker or the end of
    the text. In prose, GitHub hides only an inline comment that closes in its own paragraph,
    so an opener left open, or one whose end lies past a blank line, stays as text.
    """
    runs = []
    for kind, run in groupby(lines, key=lambda pair: pair[1]):
        text = "\n".join(line for line, _ in run)
        if kind == "block":
            text = _BLOCK_COMMENT.sub("", text)
        elif kind == "prose":
            text = "".join(_without_inline_comments(part) for part in _PARAGRAPH_BREAK.split(text))
        runs.append(text)
    return "\n".join(runs)


def _lines(body):
    """Yield (line, kind, key) for each line of body. O(n).

    kind is "code", "block" or "prose", as _shown_text reads it. key is the casefolded text of a
    level 2 or 3 heading line, or None for any other line.
    """
    fence = None
    comment = False
    paragraph = False
    for line in _LINE_BREAK.split(body.removeprefix("\ufeff")):
        kind = "code"
        prose = False
        key = None
        if fence:
            if _closes_fence(line, fence):
                fence = None
        elif comment or _COMMENT_OPEN.match(line):
            comment = "-->" not in line
            kind = "block"
        elif opened := _FENCE_OPEN.match(line):
            fence = opened.group(1)
        elif paragraph or not line.strip(" \t") or not _INDENTED_CODE.match(line):
            kind = "prose"
            key = _heading_key(line)
            prose = key is None and bool(line.strip(" \t"))
        paragraph = prose
        yield line, kind, key


def parse(body, names=None):
    """Return {casefolded heading: stripped text} for the level 2 and 3 sections of body.

    HTML comments are removed here, outside code, so every caller judges the same text GitHub
    shows.
    """
    chunks = []
    for line, kind, key in _lines(body):
        if key is not None and (names is None or key in names):
            chunks.append((key, []))
        elif chunks:
            chunks[-1][1].append((line, kind))
    sections = {}
    for key, lines in chunks:
        text = _shown_text(lines).strip()
        sections[key] = "\n\n".join(part for part in (sections.get(key, ""), text) if part)
    return sections


def shown(body):
    """Return the whole body as GitHub shows it."""
    return _shown_text([(line, kind) for line, kind, _ in _lines(body)])


def _details_ends(line):
    """Return the (start, end) of each </details> of line that is outside inline code. O(n).

    A run of backticks opens a code span only when a later run has the same length.
    """
    tokens = list(_TICKS_OR_DETAILS_END.finditer(line))
    closer = [None] * len(tokens)
    later = {}
    for index in range(len(tokens) - 1, -1, -1):
        if ticks := tokens[index][1]:
            closer[index] = later.get(len(ticks))
            later[len(ticks)] = index
    ends = []
    index = 0
    while index < len(tokens):
        if not tokens[index][1]:
            ends.append(tokens[index].span())
        elif closer[index] is not None:
            index = closer[index]
        index += 1
    return ends


def split_details(body):
    """Return (visible, blocks): the Markdown outside the <details> blocks of body, and that of each one. O(n)."""
    visible, blocks = [], [[]]
    depth = 0
    summary = []  # the lines of a summary not closed yet, dropped only when its closing tag is found
    for line, kind, _ in _lines(body):
        tagged = False
        if kind == "prose" and line.strip().casefold().startswith("<details"):
            depth += 1
            line = line.partition(">")[2]
            tagged = True
        if kind == "prose" and depth and (summary or line.strip().casefold().startswith("<summary")):
            parts = _SUMMARY_END.split(line, maxsplit=1)
            if len(parts) == 2:
                summary, line, tagged = [], parts[1], True
            elif _details_ends(line):
                blocks[-1] += summary
                summary = []
            else:
                summary.append(line)
                continue
        start = 0
        for end, after in _details_ends(line) if kind == "prose" and depth else ():
            if not depth:
                break
            if line[start:end].strip():
                blocks[-1].append(line[start:end])
            depth -= 1
            if not depth:
                blocks.append([])
            start, tagged = after, True
        line = line[start:]
        if line.strip() or not tagged:
            (blocks[-1] if depth else visible).append(line)
    blocks[-1] += summary
    return "\n".join(visible), ["\n".join(block) for block in blocks if block]


def without_required_answers(details):
    """Return details without the REQUIRED_ANSWERS heading and the text under it. O(n)."""
    kept, paragraph = [], []
    skipped = 0
    for line, kind, key in _lines(details):
        heading = _ANY_HEADING.match(line) if kind == "prose" else None
        underline = _SETEXT_UNDERLINE.match(line) if kind == "prose" and paragraph else None
        if heading:
            level = len(heading[1]) if heading[1] else int(heading[2])
            if key == REQUIRED_ANSWERS.casefold():
                skipped = min(skipped or level, level)
            elif level <= skipped:
                skipped = 0
        elif underline and (1 if underline[1][0] == "=" else 2) <= skipped:
            skipped = 0
            kept += paragraph
        if not skipped:
            kept.append(line)
        if heading or underline or kind != "prose" or not line.strip():
            paragraph = []
        else:
            paragraph.append(line)
    return "\n".join(kept)


def ticket_refs(body):
    """Return (repository or None, number) for each ticket reference in body, repeats included. O(n)."""
    return [(url_repo or repo or None, int(number)) for url_repo, repo, number in TICKET_REF.findall(body)]


def ticket_numbers(body):
    """Return the ticket numbers body references, repeats included."""
    return [number for _, number in ticket_refs(body)]
