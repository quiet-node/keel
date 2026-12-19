"""Load and validate a project's .claude/keel.toml, match paths against its globs, and find rules paths.

This is the API Keel's skills and checks import: load(), load_file(), loads(), matches(),
ConfigError, and rules_paths() with the git helpers it is built from (commit_hash, squash_tree,
diff, parse_raw, rules_among, ChangeError). The schema keywords used by shared/keel.schema.json
are interpreted here with the standard library only. Python 3.13 or later
(PurePosixPath.full_match with case_sensitive) and git 2.40 or later (--attr-source).
"""

import json
import math
import re
import subprocess
import tomllib
from pathlib import Path, PurePosixPath
from typing import NamedTuple

SCHEMA_PATH = Path(__file__).resolve().parent / "keel.schema.json"
# Rules paths whatever paths.rules lists: the config itself, and the file that redirects submodules.
ALWAYS_RULES = (".claude/keel.toml", ".gitmodules")
# A symbolic link or a submodule on either side of a change makes its path a rules path.
LINK_MODES = frozenset({"120000", "160000"})


def type_name(value):
    """Return the JSON Schema name of a parsed TOML value."""
    if isinstance(value, bool):
        return "boolean"
    for python_type, name in (
        (int, "integer"),
        (float, "number"),
        (str, "string"),
        (list, "array"),
        (dict, "object"),
    ):
        if isinstance(value, python_type):
            return name
    return type(value).__name__


def has_type(value, name):
    """Tell whether value is of the JSON Schema type name."""
    actual = type_name(value)
    return actual == name or (name == "number" and actual == "integer")


def resolve(schema, root):
    """Follow a local "$ref", keeping the keywords written next to it."""
    ref = schema.get("$ref")
    if ref is None:
        return schema
    target = root
    for part in ref.removeprefix("#/").split("/"):
        target = target[part]
    return {**resolve(target, root), **{k: v for k, v in schema.items() if k != "$ref"}}


def join(path, key):
    """Extend a dotted key path with an object key or an array index."""
    if isinstance(key, int):
        return f"{path}[{key}]"
    name = key if re.fullmatch(r"[A-Za-z0-9_-]+", key) else json.dumps(key)
    return f"{path}.{name}" if path else name


def validate_any_of(value, schema, root, path):
    """Check value against the one anyOf branch whose type it has."""
    branches = [resolve(branch, root) for branch in schema["anyOf"]]
    for branch in branches:
        if has_type(value, branch.get("type")):
            return validate(value, branch, root, path)
    expected = " or ".join(dict.fromkeys(branch["type"] for branch in branches))
    return [f"{path or 'config'}: expected {expected}, got {type_name(value)}"]


def validate(value, schema, root, path=""):
    """Return the problems of value against schema, each as "key: problem"."""
    schema = resolve(schema, root)
    label = path or "config"
    if "anyOf" in schema:
        return validate_any_of(value, schema, root, path)
    if "type" in schema and not has_type(value, schema["type"]):
        return [f"{label}: expected {schema['type']}, got {type_name(value)}"]
    if "const" in schema and value != schema["const"]:
        return [f"{label}: expected {schema['const']!r}, got {value!r}"]
    if "enum" in schema and value not in schema["enum"]:
        choices = [repr(choice) for choice in schema["enum"]]
        listed = " or ".join(choices) if len(choices) < 3 else ", ".join(choices[:-1]) + ", or " + choices[-1]
        return [f"{label}: expected {listed}, got {value!r}"]
    if isinstance(value, dict):
        return validate_object(value, schema, root, path)
    if isinstance(value, list):
        return validate_array(value, schema, root, path)
    return validate_scalar(value, schema, label)


def validate_object(value, schema, root, path):
    """Check required keys, unknown keys, and each known key's value."""
    errors = [
        f"{join(path, key)}: missing required key"
        for key in schema.get("required", [])
        if key not in value
    ]
    properties = schema.get("properties", {})
    extra = schema.get("additionalProperties", True)
    for key, item in value.items():
        if key in properties:
            errors += validate(item, properties[key], root, join(path, key))
        elif extra is False:
            errors.append(f"{join(path, key)}: unknown key")
        elif isinstance(extra, dict):
            errors += validate(item, extra, root, join(path, key))
    return errors


def validate_array(value, schema, root, path):
    """Check the item count and each item."""
    errors = []
    minimum = schema.get("minItems")
    if minimum is not None and len(value) < minimum:
        errors.append(f"{path}: expected at least {minimum} item(s), got {len(value)}")
    for index, item in enumerate(value):
        errors += validate(item, schema.get("items", {}), root, join(path, index))
    return errors


def validate_scalar(value, schema, label):
    """Check the length, pattern, and bounds of a string or number."""
    errors = []
    if isinstance(value, str):
        if len(value) < schema.get("minLength", 0):
            errors.append(f"{label}: expected at least {schema['minLength']} character(s)")
        pattern = schema.get("pattern")
        if pattern and not re.fullmatch(pattern, value):
            errors.append(f"{label}: {value!r} does not match {pattern}")
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        if isinstance(value, float) and not math.isfinite(value):
            return [f"{label}: expected a finite number, got {value}"]
        if "minimum" in schema and value < schema["minimum"]:
            errors.append(f"{label}: expected at least {schema['minimum']}, got {value}")
        if "maximum" in schema and value > schema["maximum"]:
            errors.append(f"{label}: expected at most {schema['maximum']}, got {value}")
    return errors


class ConfigError(Exception):
    """A keel.toml that cannot be read or does not match the schema.

    The message is one "key: problem" line per problem, or one line naming the
    file when it cannot be read or parsed.
    """


def load_file(path):
    """Read, parse, and validate the keel.toml at path; return it as a dict."""
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError as error:
        raise ConfigError(f"{path}: cannot read: {error.strerror}") from error
    except ValueError as error:
        raise ConfigError(f"{path}: invalid TOML: {error}") from error
    return loads(text, path)


def loads(text, label):
    """Parse and validate keel.toml text; label names its source in a one-line error."""
    try:
        config = tomllib.loads(text)
    except ValueError as error:
        raise ConfigError(f"{label}: invalid TOML: {error}") from error
    except RecursionError as error:
        raise ConfigError(f"{label}: invalid TOML: nested too deeply") from error
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    errors = validate(config, schema, schema)
    if errors:
        raise ConfigError("\n".join(errors))
    return config


def load(project_dir):
    """Return the validated <project_dir>/.claude/keel.toml; raise ConfigError."""
    return load_file(Path(project_dir) / ".claude" / "keel.toml")


def matches(path, patterns):
    """Tell whether the POSIX path matches any glob, ignoring letter case; ** matches any depth.

    A pattern ending in / names a folder and everything below it. Case is ignored because a
    checkout on macOS or Windows reads CLAUDE.md and claude.md as one file. O(G x len(path)) time
    for G globs.
    """
    if isinstance(patterns, str):
        raise TypeError("patterns must be a list of globs, not one string")
    posix = PurePosixPath(path)
    return any(
        posix.full_match(pattern + "**" if pattern.endswith("/") else pattern, case_sensitive=False)
        for pattern in patterns
    )


class ChangeError(Exception):
    """A revision, a merge, or a git command that cannot be used to judge a change; one line."""


class Record(NamedTuple):
    """One record of `git diff --raw`: the file mode before and after, and the path."""

    old_mode: str
    new_mode: str
    path: str


def git(repo_dir, *args, stdin=b""):
    """Run git in repo_dir with an argv list and return stdout; raise ChangeError with its stderr."""
    result = subprocess.run(["git", "-C", str(repo_dir), *args], input=stdin, capture_output=True, check=False)
    if result.returncode != 0:
        stderr = result.stderr.decode("utf-8", "replace").strip()
        raise ChangeError(f"git {args[0]} failed: {stderr}")
    return result.stdout.decode("utf-8", "surrogateescape")


def commit_hash(repo_dir, rev):
    """Return the full hash of the commit rev names; refuse a rev git could read as an option."""
    if not isinstance(rev, str) or not rev or rev.startswith("-") or "\0" in rev:
        raise ChangeError(f"'{rev}' is not a git revision")
    result = subprocess.run(
        ["git", "-C", str(repo_dir), "rev-parse", "--verify", "--quiet", "--end-of-options", f"{rev}^{{commit}}"],
        capture_output=True, check=False,
    )  # fmt: skip
    if result.returncode != 0:
        raise ChangeError(f"'{rev}' is not a commit")
    return result.stdout.decode("ascii").strip()


def squash_tree(repo_dir, base, head):
    """Return the tree a squash merge of commit head into commit base lands, as `git merge-tree` builds it.

    The merge builds a virtual base from every merge base, so the tree is what reaches the base
    branch, which one picked merge base can hide. Raise ChangeError on a conflict or unrelated
    histories.
    """
    result = subprocess.run(
        ["git", "-C", str(repo_dir), "merge-tree", "--write-tree", "--no-messages", base, head],
        capture_output=True, check=False,
    )  # fmt: skip
    if result.returncode == 1:
        raise ChangeError("head does not merge cleanly into base: merge or rebase")
    if result.returncode != 0:
        raise ChangeError(f"git merge-tree failed: {result.stderr.decode('utf-8', 'replace').strip()}")
    return result.stdout.decode("ascii").splitlines()[0]


def diff(repo_dir, base, tree, *options):
    """Return `git diff -z` output of base against tree with options, untouched by any attributes file.

    Attributes come from the empty tree, so no .gitattributes on either side or in the working
    tree can hide a file from the count; renames, external diffs, and text conversion are off,
    and submodules are always compared.
    """
    empty = git(repo_dir, "hash-object", "-t", "tree", "--stdin").strip()
    return git(
        repo_dir, f"--attr-source={empty}", "diff", *options, "-z", "--no-renames", "--ignore-submodules=none",
        "--no-ext-diff", "--no-textconv", "--no-color", base, tree,
    )  # fmt: skip


def parse_raw(raw):
    """Return the Records of `git diff --raw -z --no-renames` output. O(len(raw)) time and space."""
    fields = raw.split("\0")
    records = []
    for meta, path in zip(fields[0::2], fields[1::2]):
        modes = meta.removeprefix(":").split(" ")
        if not meta.startswith(":") or len(modes) < 2:
            raise ChangeError(f"unexpected git diff --raw record {meta!r}")
        records.append(Record(modes[0], modes[1], path))
    return records


def rules_among(records, config):
    """Return the paths of records that are rules paths, in record order.

    A path is a rules path when it matches paths.rules or ALWAYS_RULES, ignoring case, or when
    either side of its record is a symbolic link or a submodule. O(P x G x len(path)) time for P
    records and G globs, O(P) space.
    """
    globs = [*ALWAYS_RULES, *config.get("paths", {}).get("rules", [])]
    return [
        record.path
        for record in records
        if record.old_mode in LINK_MODES or record.new_mode in LINK_MODES or matches(record.path, globs)
    ]


def rules_paths(repo_dir, base, head, config):
    """Return the changed paths that are rules paths when head is squash merged into base.

    This is Keel's one answer to which changed paths are rules paths. base and head are git
    revisions in repo_dir; one that starts with - is refused. The change is judged on the tree
    `git merge-tree --write-tree` lands, not on base...head, so a branch with more than one merge
    base cannot hide a rules change, and a rename on the base side into a rules path counts.
    Raises ChangeError on an unsafe revision, a conflict, unrelated histories, or a git failure.

    Time: one git rev-parse per revision, one git merge-tree (proportional to the trees changed on
    either side), and one git diff over the changed trees, then O(P x G x len(path)) for P changed
    paths and G globs. Space: O(P) beyond git's own.
    """
    base_hash, head_hash = commit_hash(repo_dir, base), commit_hash(repo_dir, head)
    tree = squash_tree(repo_dir, base_hash, head_hash)
    return rules_among(parse_raw(diff(repo_dir, base_hash, tree, "--raw")), config)
