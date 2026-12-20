"""Load and validate a project's .claude/keel.toml, match paths against its globs, and find rules paths.

This is the API Keel's skills and checks import: load(), load_file(), loads(), matches(),
ConfigError, FORMAT, MIGRATIONS, migrate_text(), and rules_paths() with the git helpers it is built
from (commit_hash, squash_tree, diff, parse_raw, read_blobs, tree_links, fold, follow, fold_links,
landing_index, names_of, landings, rules_among, ChangeError, CheckoutError).
The schema keywords used by shared/keel.schema.json are interpreted here with the standard
library only. Python 3.13 or later (glob.translate) and git 2.40 or
later (--attr-source).

    keel_config.py migrate

reads keel.toml text on stdin and prints it in format FORMAT on stdout: byte for byte when no
migration applies, else as the MIGRATIONS steps edit its text, so comments and layout stay. Exit
2 with one line on stderr when the text is not a valid keel.toml once migrated. /keel:upgrade runs this command from the
release it moves a project to, so every release keeps it.
"""

import argparse
import functools
import glob
import json
import re
import subprocess
import sys
import tomllib
import unicodedata
from pathlib import Path, PurePosixPath
from typing import NamedTuple

SCHEMA_PATH = Path(__file__).resolve().parent / "keel.schema.json"
# Rules paths whatever paths.rules lists: the config itself, and the file that redirects submodules.
ALWAYS_RULES = (".claude/keel.toml", ".gitmodules")
# A symbolic link or a submodule on either side of a change makes its path a rules path.
LINK_MODES = frozenset({"120000", "160000"})
# The keel.toml format this Keel reads: the schema's version.const.
FORMAT = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))["properties"]["version"]["const"]
# n -> a function that turns format n keel.toml text into format n + 1 text, editing only the lines it must, so
# comments and every table it does not touch stay; one per format below FORMAT.
MIGRATIONS = {}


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
    return type_name(value) == name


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
    """Check the length and pattern of a string and the bounds of an integer, the schema's one numeric type.

    A pattern's error quotes the description beside it, since a bare regex tells a person little.
    """
    errors = []
    if isinstance(value, str):
        if len(value) < schema.get("minLength", 0):
            errors.append(f"{label}: expected at least {schema['minLength']} character(s)")
        elif "pattern" in schema and not re.search(schema["pattern"], value):
            errors.append(f"{label}: expected {schema['description']}, got {value!r}")
    elif isinstance(value, int):
        if "minimum" in schema and value < schema["minimum"]:
            errors.append(f"{label}: expected at least {schema['minimum']}, got {value}")
    return errors


class ConfigError(Exception):
    """A keel.toml that cannot be read or does not match the schema.

    The message is one "key: problem" line per problem, or one line naming the
    file when it cannot be read or parsed.
    """


def load_file(path):
    """Read, parse, and validate the keel.toml at path; return it as a dict.

    The bytes go to loads untouched, so a file reads exactly as the same blob read from git does.
    """
    try:
        data = Path(path).read_bytes()
    except OSError as error:
        raise ConfigError(f"{path}: cannot read: {error.strerror}") from error
    return loads(data, path)


def loads(data, label):
    """Parse, migrate, and validate keel.toml bytes; label names their source in a one-line error.

    An older format is migrated in memory before validation, so this Keel reads a file an older
    Keel wrote until the upgrade pull request rewrites it.
    """
    return migrated(data, label)[1]


def parse(text, label):
    """Return keel.toml text parsed as TOML; raise ConfigError naming label when it is not TOML."""
    try:
        return tomllib.loads(text)
    except ValueError as error:
        raise ConfigError(f"{label}: invalid TOML: {error}") from error
    except RecursionError as error:
        raise ConfigError(f"{label}: invalid TOML: nested too deeply") from error


def migrated(data, label):
    """Return (text, config): keel.toml bytes decoded, turned into format FORMAT, parsed, and validated.

    This is the one place a config is decoded: strictly as UTF-8, as TOML requires, and with no
    newline translation, so a file and a git blob holding the same bytes are judged alike. When a
    MIGRATIONS step starts at the file's version, the text goes through one step per format up to
    FORMAT and is parsed again; a version no step starts at, such as FORMAT, a newer format, or
    one that is not an integer, is left for validation to judge. Validation against the schema,
    whose version.const is FORMAT, also proves the result is in format FORMAT. Raise ConfigError.
    """
    try:
        text = data.decode("utf-8")
    except ValueError as error:
        raise ConfigError(f"{label}: invalid TOML: {error}") from error
    config = parse(text, label)
    version = config.get("version")
    if type(version) is int and version in MIGRATIONS:
        for step in range(version, FORMAT):
            text = MIGRATIONS[step](text)
        config = parse(text, label)
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    errors = validate(config, schema, schema)
    if errors:
        raise ConfigError("\n".join(errors))
    return text, config


def migrate_text(data):
    """Return keel.toml bytes in format FORMAT: data itself when no migration applies, else the text the MIGRATIONS steps write.

    Raise ConfigError for data that is not a valid keel.toml once migrated.
    """
    return migrated(data, "stdin")[0].encode("utf-8")


def load(project_dir):
    """Return the validated <project_dir>/.claude/keel.toml; raise ConfigError."""
    return load_file(Path(project_dir) / ".claude" / "keel.toml")


def fold(name):
    """Return name in the one form Keel compares names in, Unicode's canonical caseless form.

    A checkout on macOS or Windows reads CLAUDE.md and claude.md as one file, and macOS also reads
    straße and STRASSE, or an accent written as one character or as two, as one file. This is
    Unicode's canonical caseless match (D145) is NFD(casefold(NFD(name))): the inner NFD gives
    casefold every character decomposed, and the outer form puts its result in one canonical form,
    so canonically equal spellings compare equal. The outer form here is NFC, which joins the same
    spellings as NFD but keeps a composed letter one character, so a glob's ? or [...] still
    matches it once. Every name comparison in this module goes through fold, so no two disagree;
    matches also tries the plain caseless glob, as a letter that folds to two (ß to ss) is still one
    character to ? and [...].
    """
    return unicodedata.normalize("NFC", unicodedata.normalize("NFD", name).casefold())


def matches(path, patterns):
    """Tell whether the POSIX path matches any glob, comparing folded names; ** matches any depth.

    A pattern ending in / names a folder and everything below it. A path matches when its folded
    form matches the folded glob, so every spelling a checkout that ignores case reads as one file
    matches, or when it matches the glob as written ignoring case, since fold turns a letter such as
    ß or İ into two, which a glob's ? or [ß] no longer matches once. The globs are compiled once per
    list, so each later call costs one fold of the path and two regex matches. O(G x len(path))
    time for G globs.
    """
    if isinstance(patterns, str):
        raise TypeError("patterns must be a list of globs, not one string")
    folded, plain = compile_globs(tuple(patterns))
    return bool(folded.match(posix_text(fold(path))) or plain.match(posix_text(path)))


@functools.lru_cache(maxsize=16)
def compile_globs(patterns):
    """Return (folded, plain) regexes, each matching a path any glob of the tuple patterns matches.

    Each glob is read as PurePosixPath.full_match reads it, through glob.translate with hidden files
    and ** across folders: folded matches folded paths against the folded globs, and plain matches
    paths ignoring case against the globs as written. Cached, as a run matches many names against
    a few glob lists. O(G x len(glob)) time for G globs.
    """
    globs = [pattern + "**" if pattern.endswith("/") else pattern for pattern in patterns]

    def regex(texts, flags):
        """Return one regex matching any of the globs texts; never matching when there are none."""
        parts = [glob.translate(posix_text(text), recursive=True, include_hidden=True, seps="/") for text in texts]
        return re.compile("|".join(parts) or "(?!)", flags)

    return regex([fold(text) for text in globs], re.NOFLAG), regex(globs, re.IGNORECASE)


def posix_text(name):
    """Return name as PurePosixPath.full_match reads a path or a glob: normalized, and "" for "."."""
    text = str(PurePosixPath(name))
    return "" if text == "." else text


class ChangeError(Exception):
    """A revision, a merge, or a git command that cannot be used to judge a change; one line."""


class CheckoutError(ChangeError):
    """A symbolic link whose reading depends on where the checkout lies, so no landing can be proven.

    A type of its own so rules_paths can leave such a link of the base out while every other
    ChangeError, such as a limit passed, still stops the check.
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

    links is {folded link path: [targets]}, as fold_links gives. Each folder of the name is
    read both as a plain folder and through every link whose path equals it once folded: git and
    a Linux checkout read the exact path, a checkout that ignores case may read any of them, and
    every place reached counts, so no landing is lost. A way that passes more than MAX_HOPS links
    reads nothing and adds no place. Raise CheckoutError when any way meets a target that is absolute
    or holds a NUL byte, or climbs with .. above the repository, even to come back in: what such a
    way reads depends on where the checkout lies (git checks out a target only up to its NUL), so
    no landing can be proven. Raise ChangeError past MAX_NAMES places, MAX_SEGMENTS segments
    in one step, or MAX_HOPS x MAX_NAMES steps.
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
                raise CheckoutError(f"{path} climbs above the repository, so what it reads cannot be judged")
            todo.append((done[:-1], rest, hops))
            continue
        todo.append(((*done, part), rest, hops))
        if hops < MAX_HOPS:
            for target in links.get(fold("/".join([*done, part])), ()):
                if target.startswith("/") or "\0" in target:
                    raise CheckoutError(f"{path} reaches a symbolic link target that is absolute or holds a NUL byte, so what it reads cannot be judged")
                if target:
                    todo.append((done, tuple(target.split("/")) + rest, hops + 1))
    return places


def fold_links(links):
    """Return {folded link path: [targets]} for links ({path: target}), so no link is lost."""
    folded = {}
    for path, target in links.items():
        folded.setdefault(fold(path), []).append(target)
    return folded


def landing_index(landings):
    """Return landings ([(link path, where it lands)]) as a tree of folded segments, built once per tree.

    Each node is {folded segment: child node}, and its None key lists the links that land on the
    node's folder; the root is the landing "", which covers every path. So names_of finds the links
    whose landing lies above a name by walking the name's segments once, instead of testing every
    link for every name. Segments are compared, not string prefixes, because fold may change a
    name's length (straße folds to strasse), so the walk's depth is where the rest of the name
    starts. O(total length of the landings) time and space.
    """
    root = {}
    for link, landing in landings:
        node = root
        for part in landing.split("/") if landing else ():
            node = node.setdefault(fold(part), {})
        node.setdefault(None, []).append(link)
    return root


def names_of(path, index):
    """Return every name that reads path through the links of one tree, path included.

    index is the landing_index of the tree's landings. A name below a link's landing is also read
    below the link: the alias is the link followed by the name's segments below the landing. Raise
    ChangeError past MAX_NAMES names, as a link to its own folder gives endless names.
    O((MAX_NAMES + A) x len(path)) time for A (name, link) pairs whose landing lies above the name,
    at most MAX_NAMES x L for L links.
    """
    names, todo = {path}, [path]
    while todo:
        name = todo.pop()
        parts = name.split("/")
        node, depth = index, 0
        while node is not None:
            for link in node.get(None, ()):
                alias = "/".join([link, *parts[depth:]])
                if alias not in names:
                    if len(names) == MAX_NAMES:
                        raise ChangeError(f"more than {MAX_NAMES} names read {path} through symbolic links, as a link to its own folder gives")
                    names.add(alias)
                    todo.append(alias)
            node = node.get(fold(parts[depth])) if depth < len(parts) else None
            depth += 1
    return names


def rules_globs(config):
    """Return the globs of every rules path: ALWAYS_RULES, then paths.rules."""
    return [*ALWAYS_RULES, *config.get("paths", {}).get("rules", [])]


def landings(repo_dir, tree, skip_checkout=False):
    """Return [(link path, a place it lands)] for each place follow gives for each link of tree.

    A link with several places gives a pair for each. Raise ChangeError when follow does, except
    that with skip_checkout a link follow raises CheckoutError on is left out: rules_paths asks
    that for the base only, as rules_paths explains.
    """
    links = tree_links(repo_dir, tree)
    folded = fold_links(links)
    pairs = []
    for path in sorted(links):
        try:
            places = follow(path, folded)
        except CheckoutError:
            if not skip_checkout:
                raise
            continue
        pairs += [(path, landing) for landing in sorted(places)]
    return pairs


def rules_among(records, config, link_sets=()):
    """Return the paths of records that are rules paths, in record order.

    A path is a rules path when either side of its record is a symbolic link or a submodule, or
    when any name that reads it matches rules_globs(config), compared through fold. The names are the path
    itself and, for each [(link path, where it lands)] of link_sets, every name names_of gives;
    each link set is indexed once, and a name the sets share is matched once. Raise ChangeError
    when names_of does. O(S x L x len(path)) time to index S link sets of L links, then for P
    records O(P x S x (MAX_NAMES + A) x len(path)) to find names (A as names_of gives) and
    O(P x S x MAX_NAMES x G x len(path)) to match them against G globs; O(S x L x len(path) + P +
    S x MAX_NAMES) space.
    """
    globs = rules_globs(config)
    indexes = [landing_index(links) for links in link_sets if links]

    def is_rules(record):
        """Tell whether record's path is a rules path."""
        if record.old_mode in LINK_MODES or record.new_mode in LINK_MODES or matches(record.path, globs):
            return True
        return any(matches(name, globs) for name in set().union(*(names_of(record.path, index) for index in indexes)))

    return [record.path for record in records if is_rules(record)]


def rules_paths(repo_dir, base, head, config):
    """Return the changed paths that are rules paths when head is squash merged into base.

    This is Keel's one answer to which changed paths are rules paths. base and head are git
    revisions in repo_dir; one that starts with - is refused. The change is judged on the tree
    `git merge-tree --write-tree` lands, not on base...head, so a branch with more than one merge
    base cannot hide a rules change, and a rename on the base side into a rules path counts.
    A changed path also counts when it is read under a rules path through the symbolic links of
    base, head, or the landed tree: each link is followed to its end through every further link,
    on any folder of the name, and a link that lands on a folder reads everything below it. Each
    folder of the name is read as a plain folder and through every link equal to it once folded,
    so a spelling a checkout reads as the same name never hides a landing. So a
    rules file's content never changes beside code, whether the link is the file, its folder, a
    folder above it, or a chain. A link that passes more than MAX_HOPS links reads nothing here
    and is ignored. A link whose target is absolute or holds a NUL byte, or that climbs above the
    repository, reads whatever the checkout holds: on the head or the landed tree it stops the
    check, but on the base it is left out with every link that passes it. Leaving it out never hides
    a rules change: the same links on the base and the landed tree would stop the check there too,
    so they differ, and a link added, removed, or retargeted is itself a changed rules path, beside
    which fewer base names can only leave more paths that are not rules. So the pull request that
    removes such a link passes as a rules change. Raises ChangeError on an unsafe revision, a
    conflict, unrelated histories, a git failure, a link of the head or the landed tree whose
    reading depends on the checkout, or a path read under more than
    MAX_NAMES names, as a link to its own folder gives, or a link that lands in more than MAX_NAMES
    places, holds more than MAX_SEGMENTS segments while it is resolved, or takes more than
    MAX_HOPS x MAX_NAMES steps to resolve.

    Time: one git rev-parse per revision, one git merge-tree (proportional to the trees changed on
    either side), one git ls-tree and one cat-file of the link blobs per tree (O(N) for N tree
    entries), O(L x MAX_HOPS x MAX_NAMES x MAX_SEGMENTS) to follow L links, and one git diff over the changed
    trees, then rules_among's time for P changed paths. Space: O(N + P + MAX_NAMES + MAX_HOPS x MAX_NAMES x MAX_SEGMENTS) beyond git's own.
    """
    base_hash, head_hash = commit_hash(repo_dir, base), commit_hash(repo_dir, head)
    tree = squash_tree(repo_dir, base_hash, head_hash)
    link_sets = [landings(repo_dir, base_hash, skip_checkout=True), landings(repo_dir, head_hash), landings(repo_dir, tree)]
    return rules_among(parse_raw(diff(repo_dir, base_hash, tree, "--raw")), config, link_sets)


def main(argv=None):
    """Run the migrate command and return the exit code."""
    parser = argparse.ArgumentParser(prog="keel_config.py", description="Print keel.toml text from stdin in this Keel's format.")
    parser.add_argument("command", choices=["migrate"])
    parser.parse_args(argv)
    try:
        out = migrate_text(sys.stdin.buffer.read())
    except ConfigError as error:
        print("error: " + "; ".join(str(error).splitlines()), file=sys.stderr)
        return 2
    sys.stdout.buffer.write(out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
