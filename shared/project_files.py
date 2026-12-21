"""Text of the project files /keel:setup writes: the Keel pin in .claude/settings.json and .claude/keel.toml.

These functions are pure, text in and text out, and raise ValueError for input they cannot write
back whole. Python 3 standard library only.
"""

import decimal
import json
import math
import re
import tomllib

KEEL_SOURCE = {"source": "github", "repo": "quiet-node/keel"}
PLUGIN = "keel@keel"
BARE_KEY = re.compile(r"[A-Za-z0-9_-]+", re.ASCII)


def unique_object(pairs):
    """Return the JSON object pairs as a dict; raise ValueError on a repeated key, which json.loads would drop."""
    found = {}
    for key, value in pairs:
        if key in found:
            raise ValueError(f"repeats the key {key!r}")
        found[key] = value
    return found


def finite(text):
    """Return the JSON number text as a float; raise ValueError unless the float, written back, is the same decimal number as text.

    1e2 is kept, written back as 100.0; 1e-999 is refused, since it would be written back as 0.0.
    An exponent too large for decimal to read, such as 0e99999999999999999999, is refused too.
    """
    number = float(text)
    if not math.isfinite(number):
        raise ValueError(f"holds the number {text}, too large to keep")
    try:
        kept = decimal.Decimal(repr(number)) == decimal.Decimal(text)
    except decimal.InvalidOperation:
        raise ValueError(f"holds the number {text}, whose exponent is too large to keep") from None
    if not kept:
        raise ValueError(f"holds the number {text}, which would be written back as {number!r}")
    return number


def refuse_constant(name):
    """Refuse NaN and Infinity, which are not JSON and would not be written back as read."""
    raise ValueError(f"holds {name}, which is not JSON")


def read_settings(text):
    """Return settings.json text as a dict; raise ValueError for text it cannot write back whole.

    Refused: text that is not a JSON object, that repeats a key, that holds NaN, Infinity or a
    number that would be written back as another decimal number, such as 1e400 or 1e-999, or that holds a lone surrogate escape such as \\ud800, which no
    UTF-8 file can hold. O(n) in the size of text.
    """
    settings = json.loads(text, object_pairs_hook=unique_object, parse_float=finite, parse_constant=refuse_constant)
    if not isinstance(settings, dict):
        raise ValueError("must hold a JSON object")
    try:
        json.dumps(settings, ensure_ascii=False).encode("utf-8")
    except UnicodeEncodeError:
        raise ValueError("holds a lone surrogate escape, which is not text") from None
    return settings


def object_at(parent, key, label):
    """Return parent[key], set to {} when absent; raise ValueError when it is not an object."""
    value = parent.setdefault(key, {})
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be a JSON object")
    return value


def pin_settings(text, sha):
    """Return settings.json text with Keel pinned at sha and enabled, every other key kept in order.

    text is the current file, or None when there is none. Sets extraKnownMarketplaces.keel.source
    to Keel's GitHub repository at sha, keeping the other keys of the keel entry and of its source,
    and sets enabledPlugins["keel@keel"] to true. Raises ValueError for text read_settings refuses,
    when extraKnownMarketplaces, its keel entry, or enabledPlugins is not an object, and when the
    keel entry's source names anything but Keel's GitHub repository. Output is
    two-space indented with a final newline; non-ASCII text stays as written. O(n) in the size of text.
    """
    settings = {} if text is None else read_settings(text)
    marketplaces = object_at(settings, "extraKnownMarketplaces", "extraKnownMarketplaces")
    keel = object_at(marketplaces, "keel", "extraKnownMarketplaces.keel")
    source = object_at(keel, "source", "extraKnownMarketplaces.keel.source")
    if source and any(source.get(key) != value for key, value in KEEL_SOURCE.items()):
        raise ValueError("extraKnownMarketplaces.keel.source must name Keel's GitHub repository, quiet-node/keel")
    source.update({**KEEL_SOURCE, "ref": sha})
    object_at(settings, "enabledPlugins", "enabledPlugins")[PLUGIN] = True
    return json.dumps(settings, indent=2, ensure_ascii=False) + "\n"


def repin_settings(text, sha):
    """Return settings.json text with only the Keel pin's ref value replaced by sha, every other byte kept.

    The old ref's quoted text must occur exactly once in text, and the result must read back as
    the old settings with only that ref changed, and enabledPlugins must already enable Keel; otherwise ValueError, and nothing is guessed.
    O(n) in the size of text.
    """
    settings = read_settings(text)
    try:
        source = settings["extraKnownMarketplaces"]["keel"]["source"]
        old = json.dumps(source["ref"]) if isinstance(source["ref"], str) else None
    except (KeyError, TypeError):
        old = None
    if old is None:
        raise ValueError("does not pin Keel at a ref (extraKnownMarketplaces.keel.source.ref)")
    enabled = settings.get("enabledPlugins")
    if not isinstance(enabled, dict) or enabled.get(PLUGIN) is not True:
        raise ValueError(f'must set enabledPlugins["{PLUGIN}"] to true')
    new = json.dumps(sha)
    if text.count(old) != 1:
        raise ValueError("does not hold the pin's ref exactly once, so it cannot be edited in place")
    edited = text.replace(old, new)
    source["ref"] = sha
    if read_settings(edited) != settings:
        raise ValueError("would not read back as the same settings with only the ref changed")
    return edited


def toml_string(text):
    """Return text as a TOML basic string: quote, backslash, every control character and line separator escaped."""
    out = []
    for char in text:
        point = ord(char)
        if 0xD800 <= point <= 0xDFFF:
            raise ValueError("holds a lone surrogate, which is not text")
        if char in '"\\':
            out.append("\\" + char)
        elif point < 0x20 or point == 0x7F or char in "\u2028\u2029":
            out.append(f"\\u{point:04X}")
        else:
            out.append(char)
    return '"' + "".join(out) + '"'


def toml_value(value):
    """Return a bool, an integer, a string, or a list of strings as TOML; raise ValueError for anything else."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str):
        return toml_string(value)
    if isinstance(value, list) and all(isinstance(item, str) for item in value):
        return "[" + ", ".join(map(toml_string, value)) + "]"
    raise ValueError(f"cannot write {type(value).__name__} values")


def toml_line(key, value):
    """Return one `key = value` line; raise ValueError for a key that is not a bare key."""
    if not BARE_KEY.fullmatch(key):
        raise ValueError(f"cannot write the key {key!r}")
    return f"{key} = {toml_value(value)}"


def toml_text(config):
    """Return config as keel.toml text: top-level values first, then one [table] per dict, in order.

    Values are bools, integers, strings, or lists of strings; a table holds only those. Raises ValueError
    for anything else, and when the text does not read back equal to config. O(n) in the size of
    config.
    """
    lines = [toml_line(key, value) for key, value in config.items() if not isinstance(value, dict)]
    for name, table in config.items():
        if isinstance(table, dict):
            if not BARE_KEY.fullmatch(name):
                raise ValueError(f"cannot write the table {name!r}")
            lines += ["", f"[{name}]", *(toml_line(key, value) for key, value in table.items())]
    text = "\n".join(lines).lstrip("\n") + "\n"
    if tomllib.loads(text) != config:
        raise ValueError("does not read back as written")
    return text
