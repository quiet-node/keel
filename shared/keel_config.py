"""Load and validate a project's .claude/keel.toml, match paths against its globs, and find rules paths.

This is the API Keel's skills and checks import: load(), load_file(), loads(), matches(),
ConfigError, and rules_paths() and rules_change() with the git helpers they are built from (commit_hash,
squash_tree, diff, parse_raw, read_blobs, tree_links, fold, follow, fold_links, names_of, landings,
rules_among, ChangeError, LinkEscapeError).
The schema keywords used by shared/keel.schema.json are interpreted here with the standard
library only. Python 3.13 or later (PurePosixPath.full_match) and git 2.40 or
later (--attr-source).
"""

import json
import math
import re
import subprocess
import tomllib
import unicodedata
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


def validate(value, schema, root, path=""):
    """Return the problems of value against schema, each as "key: problem"."""
    schema = resolve(schema, root)
    label = path or "config"
    if "type" in schema and not has_type(value, schema["type"]):
        return [f"{label}: expected {schema['type']}, got {type_name(value)}"]
    if "const" in schema and value != schema["const"]:
        return [f"{label}: expected {schema['const']!r}, got {value!r}"]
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
    closed = schema.get("additionalProperties", True) is False
    for key, item in value.items():
        if key in properties:
            errors += validate(item, properties[key], root, join(path, key))
        elif closed:
            errors.append(f"{join(path, key)}: unknown key")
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
    """Check the length of a string and the bounds of a number."""
    errors = []
    if isinstance(value, str):
        if len(value) < schema.get("minLength", 0):
            errors.append(f"{label}: expected at least {schema['minLength']} character(s)")
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        if isinstance(value, float) and not math.isfinite(value):
            return [f"{label}: expected a finite number, got {value}"]
        if "minimum" in schema and value < schema["minimum"]:
            errors.append(f"{label}: expected at least {schema['minimum']}, got {value}")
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


def fold(name):
    """Return name in the one form Keel compares names in: Unicode NFC, then casefolded.

    A checkout on macOS or Windows reads CLAUDE.md and claude.md as one file, and macOS also reads
    straße and STRASSE, or an accent written as one character or as two, as one file.
    """
    return unicodedata.normalize("NFC", name).casefold()


def matches(path, patterns):
    """Tell whether the POSIX path matches any glob, comparing folded names; ** matches any depth.

    A pattern ending in / names a folder and everything below it. Path and pattern are compared
    through fold, so every spelling a checkout reads as one file matches. O(G x len(path)) time
    for G globs.
    """
    if isinstance(patterns, str):
        raise TypeError("patterns must be a list of globs, not one string")
    posix = PurePosixPath(fold(path))
    return any(posix.full_match(fold(pattern + "**" if pattern.endswith("/") else pattern)) for pattern in patterns)


class ChangeError(Exception):
    """A revision, a merge, or a git command that cannot be used to judge a change; one line."""


class LinkEscapeError(ChangeError):
    """A symbolic link whose target holds a NUL byte, is absolute, or climbs above the repository.

    What such a link reads depends on the checkout, not on the repository, so no check can prove
    which files it reads.
    """


class Record(NamedTuple):
    """One record of `git diff --raw`: the file mode before and after, and the path."""

    old_mode: str
    new_mode: str
    path: str
    new_oid: str = ""


def git_bytes(repo_dir, *args, stdin=b""):
    """Run git in repo_dir with an argv list and return stdout bytes; raise ChangeError with its stderr."""
    result = subprocess.run(["git", "-C", str(repo_dir), *args], input=stdin, capture_output=True, check=False)
    if result.returncode != 0:
        stderr = result.stderr.decode("utf-8", "replace").strip()
        raise ChangeError(f"git {args[0]} failed: {stderr}")
    return result.stdout


def git(repo_dir, *args, stdin=b""):
    """Run git in repo_dir with an argv list and return stdout as text; raise ChangeError with its stderr."""
    return git_bytes(repo_dir, *args, stdin=stdin).decode("utf-8", "surrogateescape")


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
        records.append(Record(modes[0], modes[1], path, modes[3] if len(modes) > 3 else ""))
    return records


def read_blobs(repo_dir, oids):
    """Return {oid: bytes} for the blobs named by full oids, in one `git cat-file --batch`.

    An oid git does not hold is left out. O(total bytes) time and space.
    """
    wanted = sorted(set(oids))
    if not wanted:
        return {}
    out = git_bytes(repo_dir, "cat-file", "--batch", stdin="".join(f"{oid}\n" for oid in wanted).encode("ascii"))
    blobs, position = {}, 0
    for oid in wanted:
        end = out.index(b"\n", position)
        header = out[position:end].split(b" ")
        position = end + 1
        if len(header) == 3 and header[1] == b"blob":
            size = int(header[2])
            blobs[oid] = out[position : position + size]
            position += size + 1
        elif len(header) == 3:
            position += int(header[2]) + 1
    return blobs


# The most links one name may pass through, as Linux's MAXSYMLINKS; the most names one path may be
# read under, and the most places one link may land; and the most segments one name may hold while
# it is resolved. Resolving one name takes at most MAX_HOPS x MAX_NAMES steps. A name past a limit
# other than MAX_HOPS cannot be judged.
MAX_HOPS = 40
MAX_NAMES = 256
MAX_SEGMENTS = 256


def tree_links(repo_dir, tree):
    """Return {path: target} for the symbolic links of the tree or commit tree, in one ls-tree and one cat-file.

    O(N) time and space for N tree entries, plus the bytes of the link blobs.
    """
    links = {}
    for entry in git(repo_dir, "ls-tree", "-r", "-z", "--full-tree", tree).split("\0"):
        meta, _, path = entry.partition("\t")
        mode, _, oid = meta.partition(" blob ")
        if mode == "120000":
            links[path] = oid
    blobs = read_blobs(repo_dir, links.values())
    return {path: blobs.get(oid, b"").decode("utf-8", "surrogateescape") for path, oid in links.items()}


def follow(path, links):
    """Return the set of places path may land once the links of links on the way are followed.

    links is {folded link path: [targets]}, as fold_links gives. Each folder of the name is read
    both as a plain folder and through every link whose path equals it once folded: git and a
    Linux checkout read the exact path, a checkout that folds names may read any of them, and
    every place reached counts, so no landing is lost. A way that passes more than MAX_HOPS links
    reads nothing and adds no place. Raise LinkEscapeError when any way meets a target that holds
    a NUL byte or is absolute, or climbs with .. above the repository, even if it would come back
    in. Raise ChangeError past MAX_NAMES places, MAX_SEGMENTS segments in one step, or
    MAX_HOPS x MAX_NAMES steps.
    O(MAX_HOPS x MAX_NAMES x MAX_SEGMENTS) time and space.
    """
    places, seen, todo = set(), set(), [((), tuple(path.split("/")), 0)]
    while todo:
        state = todo.pop()
        if state in seen:
            continue
        seen.add(state)
        if len(seen) > MAX_HOPS * MAX_NAMES:
            raise ChangeError(f"more than {MAX_HOPS * MAX_NAMES} steps resolve {path} through symbolic links")
        done, parts, hops = state
        if len(done) + len(parts) > MAX_SEGMENTS:
            raise ChangeError(f"more than {MAX_SEGMENTS} segments resolve {path} through symbolic links")
        if not parts:
            places.add("/".join(done))
            if len(places) > MAX_NAMES:
                raise ChangeError(f"more than {MAX_NAMES} places {path} lands through symbolic links")
            continue
        part, rest = parts[0], parts[1:]
        if part in ("", "."):
            todo.append((done, rest, hops))
            continue
        if part == "..":
            if not done:
                raise LinkEscapeError(f"{path} climbs above the repository through symbolic links")
            todo.append((done[:-1], rest, hops))
            continue
        todo.append(((*done, part), rest, hops))
        if hops < MAX_HOPS:
            for target in links.get(fold("/".join([*done, part])), ()):
                if "\0" in target or target.startswith("/"):
                    raise LinkEscapeError(f"{path} reaches a symbolic link target that is absolute or holds a NUL byte")
                if target:
                    todo.append((done, tuple(target.split("/")) + rest, hops + 1))
    return places


def fold_links(links):
    """Return {folded link path: [targets]} for links ({path: target}), so no link is lost."""
    folded = {}
    for path, target in links.items():
        folded.setdefault(fold(path), []).append(target)
    return folded


def names_of(path, landings):
    """Return every name that reads path through the links of one tree, path included.

    landings is [(link path, where it lands)]. A name below a link's landing is also read below the
    link: the alias is the link followed by the name's segments below the landing. Raise
    ChangeError past MAX_NAMES names, as a link to its own folder gives endless names.
    O(MAX_NAMES x L x len(path)) time for L links.
    """
    names, todo = {path}, [path]
    while todo:
        name = todo.pop()
        for link, landing in landings:
            if is_under(name, landing):
                depth = len(landing.split("/")) if landing else 0
                alias = "/".join([link, *name.split("/")[depth:]])
                if alias not in names:
                    if len(names) == MAX_NAMES:
                        raise ChangeError(f"more than {MAX_NAMES} names read {path} through symbolic links, as a link to its own folder gives")
                    names.add(alias)
                    todo.append(alias)
    return names


def is_under(path, target):
    """Tell whether path is target or lies below it, comparing folded segments; "" covers every path."""
    under = [fold(part) for part in target.split("/")] if target else []
    return [fold(part) for part in path.split("/")[: len(under)]] == under


def rules_globs(config):
    """Return the globs of every rules path: ALWAYS_RULES, then paths.rules."""
    return [*ALWAYS_RULES, *config.get("paths", {}).get("rules", [])]


def landings(repo_dir, tree):
    """Return ([(link path, a place it lands)], [link paths follow cannot prove]) for the links of tree.

    Each place follow gives for each link is one pair; a link with no place inside the repository
    is left out, and one with several places gives a pair for each. A link for which follow raises
    LinkEscapeError gives no pair and is listed instead. Raise ChangeError when follow does
    otherwise.
    """
    links = tree_links(repo_dir, tree)
    folded = fold_links(links)
    pairs, unproven = [], []
    for path in sorted(links):
        try:
            pairs += [(path, landing) for landing in sorted(follow(path, folded))]
        except LinkEscapeError:
            unproven.append(path)
    return pairs, unproven


def rules_among(records, config, link_sets=()):
    """Return the paths of records that are rules paths, in record order.

    A path is a rules path when either side of its record is a symbolic link or a submodule, or
    when any name that reads it matches rules_globs(config), compared through fold. The names are the path
    itself and, for each [(link path, where it lands)] of link_sets, every name names_of gives.
    Raise ChangeError when names_of does. O(P x S x MAX_NAMES x (G + L) x len(path)) time for P
    records, S link sets, G globs, and L links, O(P + MAX_NAMES) space.
    """
    globs = rules_globs(config)

    def is_rules(record):
        """Tell whether record's path is a rules path."""
        if record.old_mode in LINK_MODES or record.new_mode in LINK_MODES or matches(record.path, globs):
            return True
        return any(matches(name, globs) for links in link_sets if links for name in names_of(record.path, links))

    return [record.path for record in records if is_rules(record)]


class RulesChange(NamedTuple):
    """The changed paths, the rules paths among them, and the links that leave rules unproven."""

    changed: list
    rules: list
    unproven: list


def rules_change(repo_dir, base, head, config):
    """Return the RulesChange of squash merging head into base.

    base and head are git revisions in repo_dir; one that starts with - is refused. The change is
    judged on the tree `git merge-tree --write-tree` lands, not on base...head, so a branch with
    more than one merge base cannot hide a rules change, and a rename on the base side into a
    rules path counts. A changed path also counts as a rules path when it is read under one
    through the symbolic links of base, head, or the landed tree: each link is followed to its end
    through every further link, on any folder of the name, and a link that lands on a folder reads
    everything below it. Names are compared through fold, so a spelling a checkout reads as the
    same file never hides a landing. So a rules file's content never changes beside code, whether
    the link is the file, its folder, a folder above it, or a chain. A link that passes more than
    MAX_HOPS links reads nothing and is ignored. A link whose target holds a NUL byte, is
    absolute, or climbs above the repository on any way reads what the checkout holds, so it is
    listed in unproven, sorted, once: while unproven is not empty, no changed path is proven
    outside the rules paths. Raises ChangeError on an unsafe revision, a conflict, unrelated
    histories, a git failure, or a path read under more than MAX_NAMES names, as a link to its
    own folder gives, or a link that lands in more than MAX_NAMES places, holds more than
    MAX_SEGMENTS segments while it is resolved, or takes more than MAX_HOPS x MAX_NAMES steps to
    resolve.

    Time: one git rev-parse per revision, one git merge-tree (proportional to the trees changed on
    either side), one git ls-tree and one cat-file of the link blobs per tree (O(N) for N tree
    entries), O(L x MAX_HOPS x MAX_NAMES x MAX_SEGMENTS) to follow L links, and one git diff over the changed
    trees, then rules_among's time for P changed paths. Space: O(N + P + MAX_NAMES + MAX_HOPS x MAX_NAMES x MAX_SEGMENTS) beyond git's own.
    """
    base_hash, head_hash = commit_hash(repo_dir, base), commit_hash(repo_dir, head)
    tree = squash_tree(repo_dir, base_hash, head_hash)
    sides = [landings(repo_dir, side) for side in (base_hash, head_hash, tree)]
    records = parse_raw(diff(repo_dir, base_hash, tree, "--raw"))
    rules = rules_among(records, config, [pairs for pairs, _ in sides])
    unproven = sorted({path for _, paths in sides for path in paths})
    return RulesChange([record.path for record in records], rules, unproven)


def rules_paths(repo_dir, base, head, config):
    """Return the changed paths that are rules paths when head is squash merged into base.

    This is Keel's one answer to which changed paths are rules paths, as rules_change judges them.
    While a link leaves the rules unproven, every changed path is returned, since any of them may
    be read under a rules path. Raises ChangeError as rules_change does.
    """
    change = rules_change(repo_dir, base, head, config)
    return change.changed if change.unproven else change.rules
