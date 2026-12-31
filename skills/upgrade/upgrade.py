#!/usr/bin/env python3
"""Move the project whose checkout is --root to the newest Keel release.

    upgrade.py [--yes CODE] [--root DIR]

Steps, in order, each printing one line `PASS|DONE|ASK|TODO|FAIL <step>: <text>`; before the
owner's yes, the upgrade adds `DIFF upgrade: <path>` lines, each followed by the unified diff of
that file with every line indented four spaces:

1. repo: setup's repo step without its admin check: the one GitHub repository origin names, not a
   fork. Any user with access may run it; the ticket is guarded by project.owners at --yes.
2. installed: the Keel commit whose tree equals the installed plugin's files, hashed with a
   temporary object database and index so nothing is written there. The candidates are the
   newest release, the tag of the installed version, both pins, and the checkout's pin.
3. release: Keel's newest release, its tag peeled to a commit, which must be on Keel's main.
4. pins: the .claude/settings.json pin and the caller's pin on the default branch, each a full
   hash, and whether they equal each other, the installed commit, and the newest release.
5. upgrade or sync, decided by ancestry alone, never by dates or names. When the newest release
   is ahead of a pin and behind none, the upgrade pull request: the settings pin moved with every
   other key kept, the whole caller replaced by the release's, and keel.toml rewritten when the
   release's format is newer: this Keel's own code applies the release's migrations.json, data
   only, line by line. A release other than the installed one is fetched by its full hash into a
   temporary folder, and its caller, schema, and migrations.json are read there as data; no file
   of it runs, and a step this Keel cannot apply is refused.
   Without --yes the run shows each file and asks; with --yes it opens one chore ticket, pushes
   chore/<n>-keel-upgrade from a temporary worktree, opens the pull request, and installs
   nothing. Else, when both pins are equal and ahead of the installed Keel, the sync: with --yes
   it installs the pinned commit through claude plugin, leaves the checkout unchanged, and
   says DONE only once the files installed for this checkout hash to the pin's tree.

Each ASK line ends with an approval code, a hash of what it shows: for the upgrade the tag, the
release, and each shown file's path and new text; for the sync the pin. --yes takes that code,
and a yes run recomputes everything and refuses when its code differs, so the yes acts only on
what the owner saw. Nothing is written before every read passes, and nothing moves to an older commit or off Keel's
main. Exit 0 when everything is up to date, 1 when a step waits for the user (ASK or TODO), 2
when a step is refused or fails. Every command runs with a timeout and no shell. Python 3.13 or
later, standard library only.
"""

import argparse
import contextlib
import difflib
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path, PurePosixPath
from typing import NamedTuple

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "shared"))  # the shared modules live in shared/, beside skills/
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "setup"))  # setup's helpers, reused by import

import keel_config  # noqa: E402
import project_files  # noqa: E402
import setup  # noqa: E402
from setup import (  # noqa: E402
    CALLER,
    FULL_SHA,
    KEEL_TOML,
    KEEL_WORKFLOW,
    OPEN_LIMIT,
    SETTINGS,
    USES,
    ZEROS,
    NotFound,
    Stop,
    Wait,
    check_repo,
    commit_files,
    create_pull_request,
    fetch_tip,
    file_at,
    file_on,
    gh,
    gh_json,
    git,
    target_repo,
)

PLUGIN_ROOT = Path(__file__).resolve().parents[2]  # the installed Keel
KEEL = "quiet-node/keel"
KEEL_URL = "https://github.com/quiet-node/keel"  # fetched by a full commit hash only, never a name
FILE_CAP = 1 << 16  # bytes the caller or the schema of a fetched release may hold
SCHEMA = "shared/keel.schema.json"  # the keel.toml schema, read for its format only, in Keel's tree
MIGRATIONS = "shared/migrations.json"  # the keel.toml migrations, data only, in Keel's tree
CLAUDE_TIMEOUT = 300  # seconds one claude plugin command may run
KEEL_REPO = {"full_name": KEEL}  # Keel's repository, as setup.file_on takes it
TICKET_LABELS = ("type: chore", "size: S")
CALLER_TEMPLATE = "skills/pr-check/keel-pr-check.yml"  # the caller, with zeros for the pin, in Keel's tree
STATUSES = ("ahead", "behind", "identical", "diverged")  # where the compare API puts its head against its base
UPGRADE_BRANCH = re.compile(r"chore/[0-9]+-keel-upgrade", re.ASCII)  # the head branch of an upgrade pull request
TAG = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*", re.ASCII)  # a tag name safe in a URL path, refused when it holds ..
# The files that the hash of an installed copy leaves out: what Claude Code adds beside the plugin, and Python's bytecode.
UNHASHED = (":(exclude).in_use", ":(exclude).orphaned_at", ":(exclude,glob)**/__pycache__/**")


def isolated_env(**extra):
    """Return an environment of PATH, git config cut off from every user and system file, and extra.

    So no setting of the user's, such as an excludes file, a url.insteadOf, or a filter, changes
    what git reads or fetches.
    """
    return {"PATH": os.environ.get("PATH", os.defpath), "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1", **extra}


def plugin_tree(root, step="installed"):
    """Return the git tree hash of the files under root, the tree a commit of exactly those files has; a git failure names step.

    The object database and index are temporary, so nothing is written under root. Ignored files
    count, since an install copies them, and UNHASHED does not. O(size of the files).
    """
    with tempfile.TemporaryDirectory() as tmp:
        env = isolated_env(GIT_DIR=str(Path(tmp) / "git"), GIT_INDEX_FILE=str(Path(tmp) / "index"))
        git(tmp, "init", "--quiet", "--bare", step=step, env=env)
        options = ("-c", "core.autocrlf=false", "-c", f"core.excludesFile={os.devnull}", f"--work-tree={root}")
        git(root, *options, "add", "-A", "-f", "--", ".", *UNHASHED, step=step, env=env)
        return git(root, *options, "write-tree", step=step, env=env).strip()


class Pins(NamedTuple):
    """What the default branch pins Keel at: the settings.json and caller texts and the commit each pins."""

    settings_text: str
    caller_text: str
    settings: str
    caller: str


def full_sha(value, what, step):
    """Return value when it is a full 40-character commit hash; raise Stop naming what it is otherwise.

    Every hash GitHub answers with passes here before it reaches a URL or an argument list.
    """
    if not isinstance(value, str) or not FULL_SHA.fullmatch(value):
        raise Stop(f"FAIL {step}: {what} is not a full 40-character commit hash")
    return value


def tag_name(tag, step):
    """Return tag when it is a tag name safe in a URL path; raise Stop naming step otherwise."""
    if not isinstance(tag, str) or not TAG.fullmatch(tag) or ".." in tag:
        raise Stop(f"FAIL {step}: {tag!r} is not a tag name Keel uses")
    return tag


def tag_commit(tag, step):
    """Return the commit Keel's tag names, peeling an annotated tag; None when Keel has no such tag.

    The tag is read through git/ref/tags, which a branch of the same name cannot shadow.
    """
    try:
        target = gh_json(step, "api", f"repos/{KEEL}/git/ref/tags/{tag_name(tag, step)}", missing_ok=True)["object"]
    except NotFound:
        return None
    if target["type"] == "tag":
        target = gh_json(step, "api", f"repos/{KEEL}/git/tags/{full_sha(target['sha'], f'the tag object of {tag}', step)}")["object"]
    if target["type"] != "commit":
        raise Stop(f"FAIL {step}: tag {tag} does not point at a commit")
    return full_sha(target["sha"], f"the commit of tag {tag}", step)


def compare(base, head, step):
    """Return where head stands against base in Keel's history: ahead, behind, identical, or diverged.

    Ancestry alone decides, never dates or names. One page of one commit, so the answer stays small.
    """
    found = gh_json(step, "api", f"repos/{KEEL}/compare/{base}...{head}?per_page=1")["status"]
    if found not in STATUSES:
        raise Stop(f"FAIL {step}: GitHub compares {base} with {head} as {found!r}")
    return found


def on_main(sha, step):
    """Return True when the commit sha is on Keel's main."""
    return compare(sha, "main", step) in ("ahead", "identical")


def settings_pin(text):
    """Return the Keel commit settings.json text pins; raise ValueError, its message ending the sentence "settings.json ...", unless the pin is a full hash and the source names Keel's repository.

    Claude Code loads the marketplace named keel from settings.json, so a source other than
    project_files.KEEL_SOURCE, apart from its ref, would load another repository's plugin.
    """
    try:
        source = project_files.read_settings(text)["extraKnownMarketplaces"]["keel"]["source"]
    except (ValueError, KeyError, TypeError):
        source = None
    ref = source.get("ref") if isinstance(source, dict) else None
    if not isinstance(ref, str) or not FULL_SHA.fullmatch(ref):
        raise ValueError("must pin Keel at a full 40-character commit hash (extraKnownMarketplaces.keel.source.ref)")
    if {key: value for key, value in source.items() if key != "ref"} != project_files.KEEL_SOURCE:
        raise ValueError(f"does not pin Keel's repository {KEEL}; fix it by hand")
    return ref


def caller_pin(text):
    """Return the commit the caller text calls Keel's pr-check workflow at; raise ValueError unless it calls it once, at a full 40-character hash."""
    calls = [ref.partition("@")[2] for ref in USES.findall(text) if ref.partition("@")[0] == KEEL_WORKFLOW]
    if len(calls) != 1 or not FULL_SHA.fullmatch(calls[0]):
        raise ValueError(f"must call {KEEL_WORKFLOW} once, at a full 40-character commit hash")
    return calls[0]


def read_pins(repo):
    """Return the Pins of the default branch; raise Stop unless the caller exists, both pins are full hashes, and settings.json names Keel's repository."""
    default = repo["default_branch"]
    caller = file_on(repo, CALLER, default, "pins")
    if caller is None:
        raise Stop(f"FAIL pins: no caller on {default}; run /keel:setup first")
    settings = file_on(repo, SETTINGS, default, "pins")
    try:
        ref = settings_pin(settings)
    except ValueError as error:
        raise Stop(f"FAIL pins: {SETTINGS} on {default} {error}") from None
    try:
        call = caller_pin(caller)
    except ValueError:
        raise Stop(f"FAIL pins: {CALLER} on {default} must call {KEEL_WORKFLOW} once, at a full 40-character commit hash") from None
    return Pins(settings, caller, ref, call)


def newest_release():
    """Return (tag, commit) of Keel's newest release; raise Stop unless the commit is on Keel's main."""
    tag = gh_json("release", "api", f"repos/{KEEL}/releases/latest")["tag_name"]
    sha = tag_commit(tag, "release")
    if sha is None:
        raise Stop(f"FAIL release: Keel has no tag {tag}")
    if not on_main(sha, "release"):
        raise Stop(f"FAIL release: {tag} points at {sha}, which is not on Keel's main")
    return tag, sha


def installed_commit(root, release, pins):
    """Return the Keel commit whose tree equals the installed files; raise Stop when no candidate's does.

    The candidates are the newest release, the tag of the installed version, both pins, and the
    checkout's settings.json pin when it is a full hash. A file name or a version proves nothing:
    only a tree equal to the files that run. One gh call per candidate.
    """
    try:
        version = json.loads((PLUGIN_ROOT / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))["version"]
    except (OSError, ValueError, KeyError, TypeError):
        raise Stop("FAIL installed: cannot read the version of the installed Keel") from None
    try:
        checkout = setup.pinned_ref((root / SETTINGS).read_text(encoding="utf-8"))
    except OSError:
        checkout = None
    candidates = [release, tag_commit(f"v{version}", "installed"), pins.settings, pins.caller]
    if isinstance(checkout, str) and FULL_SHA.fullmatch(checkout):
        candidates.append(checkout)
    tree = plugin_tree(PLUGIN_ROOT)
    for sha in dict.fromkeys(candidate for candidate in candidates if candidate):
        try:
            found = gh_json("installed", "api", f"repos/{KEEL}/git/commits/{sha}", missing_ok=True)
        except NotFound:
            continue
        if found["tree"]["sha"] == tree:
            return sha
    raise Stop("FAIL installed: cannot prove which Keel commit is installed")


def relation(sha, pins):
    """Return which of the two pins sha equals, in words."""
    if sha == pins.settings == pins.caller:
        return "equals both pins"
    if sha in (pins.settings, pins.caller):
        return f"equals the {'settings' if sha == pins.settings else 'caller'} pin only"
    return "equals neither pin"


def print_diff(path, old, new):
    """Print a DIFF line naming path, then the unified diff of old to new with every line indented four spaces."""
    print(f"DIFF upgrade: {path}")
    for line in difflib.unified_diff(old.splitlines(), new.splitlines(), f"a/{path}", f"b/{path}", lineterm=""):
        print(f"    {line}")


def base_config(text, default):
    """Return (project.owners, rules globs) of the default branch's keel.toml text, read as plain TOML.

    Not validated by this Keel's schema: the file is in the format of the pinned Keel, which may
    be newer than the installed one when the migration comes from the release.
    """
    try:
        config = tomllib.loads(text)
    except tomllib.TOMLDecodeError as error:
        raise Stop(f"FAIL upgrade: {KEEL_TOML} on {default} is not TOML: {error}") from None
    project, paths = config.get("project"), config.get("paths", {})
    owners = project.get("owners") if isinstance(project, dict) else None
    rules = paths.get("rules", []) if isinstance(paths, dict) else None
    if not all(isinstance(names, list) and all(isinstance(name, str) for name in names) for names in (owners, rules)):
        raise Stop(f"FAIL upgrade: {KEEL_TOML} on {default} must hold project.owners and paths.rules as lists of strings")
    return owners, keel_config.rules_globs(config)


def check_old_caller(pins):
    """Raise Stop unless the default branch's caller is Keel's caller at its pin, as setup wrote it."""
    template = file_on(KEEL_REPO, CALLER_TEMPLATE, pins.caller, "pins")
    if template is None or pins.caller_text != template.replace(ZEROS, pins.caller):
        raise Stop(f"FAIL pins: the caller was edited by hand; make {CALLER} Keel's caller at {pins.caller} again, or move Keel by hand")


def shown(data):
    """Return the first line of data, bytes a command wrote, with each character a terminal could act on as ?."""
    line = next((line for line in data.decode("utf-8", "replace").splitlines() if line.strip()), "no message")
    return "".join(char if char.isprintable() else "?" for char in line.strip())


@contextlib.contextmanager
def release_tree(release):
    """Yield a temporary checkout of Keel at the commit release, fetched by its full hash and nothing else.

    git checks every object against its hash, and FETCH_HEAD must equal release, so the files are
    exactly that commit's. git reads no user or system config, so no url.insteadOf, filter, or
    hook applies. The checkout is removed on exit.
    """
    with tempfile.TemporaryDirectory() as tmp:
        tree, env = Path(tmp) / "keel", isolated_env(GIT_TERMINAL_PROMPT="0")
        git(tmp, "init", "--quiet", str(tree), step="upgrade", env=env)
        git(tree, "fetch", "--quiet", "--depth", "1", "--no-tags", KEEL_URL, release, step="upgrade", env=env)
        fetched = git(tree, "rev-parse", "FETCH_HEAD", step="upgrade", env=env).strip()
        if fetched != release:
            raise Stop(f"FAIL upgrade: fetched {fetched}, not the release {release}")
        git(tree, "-c", "core.autocrlf=false", "checkout", "--quiet", "--detach", release, step="upgrade", env=env)
        yield tree


def release_bytes(tree, path, cap):
    """Return the bytes of path in the fetched tree; raise ValueError when it or a folder above it is a symbolic link, it is not a regular file, or it holds more than cap bytes.

    So a link in a release cannot make /keel:upgrade read a file of this machine.
    """
    place = tree
    for part in PurePosixPath(path).parts:
        place = place / part
        if place.is_symlink():
            raise ValueError(f"{path} passes through a symbolic link")
    if not place.is_file():
        raise ValueError(f"{path} is not a file")
    with place.open("rb") as file:
        data = file.read(cap + 1)
    if len(data) > cap:
        raise ValueError(f"{path} holds more than {cap} bytes")
    return data


def release_schema(tree, tag):
    """Return the keel.toml schema of the release fetched at tree, read as JSON data; raise Stop unless its version.const, the format, is an integer."""
    try:
        schema = json.loads(release_bytes(tree, SCHEMA, FILE_CAP))
        found = schema["properties"]["version"]["const"]
    except (ValueError, KeyError, TypeError, RecursionError):
        found = None
    if type(found) is not int:
        raise Stop(f"FAIL upgrade: cannot read the keel.toml format of {tag}")
    return schema


def migrate(keel_text, owners, schema, migrations, tag, default):
    """Return keel_text moved to the format of schema by the steps of migrations(), the bytes of a migrations.json, read only when the format changed.

    The steps are data that this Keel applies with its own code, so nothing of the release runs. A
    file already in the format is returned as it is; any other result must keep owners as
    project.owners, be in the format, and pass schema, checked by this Keel's validator. A schema
    the validator cannot read, such as a pattern that is no regex, is refused.
    """
    target = schema["properties"]["version"]["const"]
    version = tomllib.loads(keel_text).get("version")
    if type(version) is int and version == target:
        return keel_text
    try:
        steps = keel_config.read_migrations(migrations())
    except (OSError, ValueError):
        raise Stop(f'FAIL upgrade: {tag} needs a keel.toml change this Keel cannot apply; install {tag} by hand (README "Updating Keel"), type /reload-plugins, then run /keel:upgrade') from None
    try:
        text = keel_config.apply_migrations(keel_text, steps, target)
    except ValueError as error:
        raise Stop(f"FAIL upgrade: cannot migrate {KEEL_TOML} on {default} to {tag}: {error}; fix it by hand") from None
    config = tomllib.loads(text)
    project = config.get("project")
    if type(config.get("version")) is not int or config["version"] != target or not isinstance(project, dict) or project.get("owners") != owners:
        raise Stop(f"FAIL upgrade: the migration of {tag} gave no valid keel.toml; check it by hand")
    try:
        errors = keel_config.validate(config, schema, schema)
    except (KeyError, IndexError, TypeError, AttributeError, ValueError, RecursionError, re.error):
        raise Stop(f"FAIL upgrade: cannot read the keel.toml format of {tag}") from None
    if errors:
        raise Stop(f"FAIL upgrade: the migration of {tag} gave no valid keel.toml; check it by hand")
    return text


def release_files(keel_text, owners, installed, tag, release, default):
    """Return (caller text, keel.toml text) as the release writes them: its caller pinned at itself, and keel.toml in its format.

    When the release is installed, the caller template, the schema, and migrations.json are this
    Keel's own, and the result is loaded as this Keel loads any keel.toml. Otherwise the three are
    read as data from the release's tree, fetched by its hash, and no file of it runs.
    """
    if release == installed:
        schema = json.loads(keel_config.SCHEMA_PATH.read_text(encoding="utf-8"))
        text = migrate(keel_text, owners, schema, keel_config.MIGRATIONS_PATH.read_bytes, tag, default)
        keel_config.loads(text.encode("utf-8"), KEEL_TOML)
        return setup.caller_text(release), text
    with release_tree(release) as tree:
        try:
            template = release_bytes(tree, CALLER_TEMPLATE, FILE_CAP).decode("utf-8")
        except ValueError:
            raise Stop(f"FAIL upgrade: cannot read the caller of {tag}") from None
        if template.count(ZEROS) != 1:
            raise Stop(f"FAIL upgrade: the caller of {tag} must hold exactly one zero hash")
        migrated = migrate(keel_text, owners, release_schema(tree, tag), lambda: release_bytes(tree, MIGRATIONS, keel_config.MIGRATIONS_CAP), tag, default)
        return template.replace(ZEROS, release), migrated


def blob_hash(text):
    """Return the git blob hash of text as UTF-8, so a file is compared byte for byte, line ends included."""
    data = text.encode("utf-8")
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def open_upgrade(repo, files, tag):
    """Return the URL of the open upgrade pull request that makes exactly the changes files, {path: text}, of tag, or None when none is open.

    Only an upgrade branch of this repository counts, never a fork's, so no one outside it can
    stop an upgrade. Each such pull request must target the default branch and modify exactly the
    paths of files, none renamed onto, to the same text at its head commit; any other is refused,
    so /keel:upgrade never points the owner at a rules change it did not compute. Reads at most
    OPEN_LIMIT open pull requests; reaching it is refused, since one past it could be missed. One
    gh call per upgrade pull request and per file of it.
    """
    name = repo["full_name"]
    found = gh_json("upgrade", "pr", "list", "--repo", name, "--state", "open", "--limit", str(OPEN_LIMIT), "--json", "url,headRefName,isCrossRepository")
    if len(found) >= OPEN_LIMIT:
        raise Stop(f"FAIL upgrade: {OPEN_LIMIT} or more open pull requests; close some, then run /keel:upgrade again")
    own = [pull["url"] for pull in found if pull.get("isCrossRepository") is False and UPGRADE_BRANCH.fullmatch(pull["headRefName"])]
    for url in own:
        view = gh_json("upgrade", "pr", "view", url, "--repo", name, "--json", "baseRefName,headRefOid,files")
        head = full_sha(view["headRefOid"], f"the head of {url}", "upgrade")
        changes = sorted((file["path"], file["changeType"]) for file in view["files"])
        if (
            view["baseRefName"] != repo["default_branch"]
            or changes != sorted((path, "MODIFIED") for path in files)
            or any(file_on(repo, path, head, "upgrade") != text for path, text in files.items())
        ):
            raise Stop(f"FAIL upgrade: {url} is an open upgrade pull request that does not match {tag}; check it by hand")
    return own[0] if own else None


def create_ticket(repo, title, body):
    """Open the issue with the TICKET_LABELS and return (its URL, its number); raise Stop unless gh prints an issue URL of this repository.

    Each label is created first. gh fails for a label that exists and leaves it as it is, so that
    failure is passed over; a label still missing makes gh refuse the issue.
    """
    name = repo["full_name"]
    for label in TICKET_LABELS:
        try:
            gh("upgrade", "label", "create", label, "--repo", name)
        except Stop:
            pass
    with tempfile.NamedTemporaryFile("w", suffix=".md", encoding="utf-8") as file:
        file.write(body)
        file.flush()
        labels = [part for label in TICKET_LABELS for part in ("--label", label)]
        out = gh("upgrade", "issue", "create", "--repo", name, "--title", title, "--body-file", file.name, *labels)
    url = out.strip().splitlines()[-1] if out.strip() else ""
    found = re.fullmatch(rf"https://github\.com/{re.escape(name)}/issues/([0-9]+)", url, re.IGNORECASE | re.ASCII)
    if found is None:
        raise Stop(f"FAIL upgrade: gh issue create printed {url!r}, not an issue of {name}")
    return url, int(found.group(1))


def ticket_body(tag, release, old, files):
    """Return the chore ticket of the upgrade, in Keel's ticket layout."""
    paths = ", ".join(f"`{path}`" for path in files)
    them = "it" if len(files) == 1 else "them"
    return (
        "## Type\n\nchore\n\n"  # the check of an older pinned release reads the type here, not from the label
        f"## Problem\n\nThe project pins Keel at {old}. Keel's newest release is {tag}, commit `{release}`.\n\n"
        f"## Acceptance criteria\n\n- [ ] The pull request changes {paths} as `/keel:upgrade` showed {them}, and nothing else.\n\n"
        f"## Out of scope\n\n- Installing {tag} on any machine: each clone runs `/keel:upgrade` once this merges.\n"
    )


def pull_body(number, tag, release, old, files):
    """Return the description of the upgrade pull request that closes ticket number, in Keel's layout."""
    paths = ", ".join(f"`{path}`" for path in files)
    return (
        f"Closes #{number}\n\n## Problem\n\nThe project pins Keel at {old}, which is not the newest release.\n\n"
        f"## What changed\n\n- The project moves to Keel {tag}, commit `{release}`, by changes to {paths}.\n"
        "- This is a rules change: it changes the checks that judge every other pull request.\n\n"
        "Opened by `/keel:upgrade`.\n"
    )


def left_behind(root, repo, ticket, number, branch):
    """Close the new issue as not planned after its pull request could not open; return what the failed upgrade leaves, in words.

    That is the ticket, closed now or to close by hand, and the branch when it is on origin, to
    delete by hand. One gh call and one git ls-remote.
    """
    try:
        gh("upgrade", "issue", "close", str(number), "--repo", repo["full_name"], "--reason", "not planned", "--comment", "/keel:upgrade could not open the pull request")
        left = f"closed {ticket} as not planned"
    except Stop:
        left = f"close {ticket} by hand"
    try:
        pushed = bool(git(root, "ls-remote", "--heads", "origin", f"refs/heads/{branch}", step="upgrade").strip())
    except Stop:
        return f"{left}; delete the branch {branch} on origin if it is there"
    return f"{left}; delete the branch {branch} on origin" if pushed else left


def approval_code(*shown):
    """Return the approval code of what an ASK line shows: the first 16 hex of the sha256 of shown as JSON.

    JSON quotes each field, so no text can shift into the next one and give the same code.
    """
    return hashlib.sha256(json.dumps(shown).encode("utf-8")).hexdigest()[:16]


def upgrade(root, repo, pins, installed, tag, release, yes):
    """Show, then on the owner's yes, the approval code yes, open the pull request that moves both pins to the release.

    It replaces only the settings pin's ref, keeping every other byte, replaces the whole caller with the
    release's, and rewrites keel.toml when the release's format is newer. The pull request
    must pass the required check, so its files are all rules paths or none are.
    When the branch or the pull request fails after the ticket opened, the ticket is closed as not
    planned, and the FAIL line names it and any pushed branch to delete.
    """
    default = repo["default_branch"]
    keel_text = file_on(repo, KEEL_TOML, default, "upgrade")
    if keel_text is None:
        raise Stop(f"FAIL upgrade: no {KEEL_TOML} on {default}; run /keel:setup first")
    owners, globs = base_config(keel_text, default)
    check_old_caller(pins)
    try:
        settings = project_files.repin_settings(pins.settings_text, release)
    except ValueError as error:
        raise Stop(f"FAIL upgrade: {SETTINGS} on {default} {error}; fix it by hand") from None
    caller, migrated = release_files(keel_text, owners, installed, tag, release, default)
    base = {SETTINGS: pins.settings_text, CALLER: pins.caller_text, KEEL_TOML: keel_text}
    files = {path: text for path, text in {SETTINGS: settings, CALLER: caller, KEEL_TOML: migrated}.items() if text != base[path]}
    rules = [keel_config.matches(path, globs) for path in files]
    if any(rules) and not all(rules):
        raise Stop(f"FAIL pins: add {SETTINGS} and {CALLER} to paths.rules first; the required check refuses a pull request that changes a rules path beside other files")
    old = " and ".join(dict.fromkeys((pins.settings, pins.caller)))
    code = approval_code("upgrade", tag, release, list(files.items()))
    if yes is None:
        for path, text in files.items():
            print_diff(path, base[path], text)
        raise Wait(f"ASK upgrade: move Keel from {old} to {tag} ({release}), approval code {code}")
    if yes != code:
        raise Stop("FAIL upgrade: what /keel:upgrade would open changed since you said yes; run /keel:upgrade again")
    login = gh_json("upgrade", "api", "user")["login"]
    if login.casefold() not in {owner.casefold() for owner in owners}:
        raise Stop(f"FAIL upgrade: {login} is not in project.owners of {KEEL_TOML}, so the ticket would not count")
    url = open_upgrade(repo, files, tag)
    if url:
        raise Wait(f"TODO merge: {url}, then run /keel:upgrade to install it")
    tip = fetch_tip(root, repo, "upgrade")
    if any(git(root, "rev-parse", f"{tip}:{path}", step="upgrade").strip() != blob_hash(text) for path, text in base.items()):
        raise Stop(f"FAIL upgrade: {default} changed while /keel:upgrade read it; run /keel:upgrade again")
    title = f"chore: move Keel to {tag}"
    marked = " and ".join(f"`{pin}`" for pin in dict.fromkeys((pins.settings, pins.caller)))
    ticket, number = create_ticket(repo, title, ticket_body(tag, release, marked, files))
    print(f"DONE ticket: opened {ticket}")
    branch = f"chore/{number}-keel-upgrade"
    body = pull_body(number, tag, release, marked, files)
    try:
        commit_files(root, tip, branch, title, files, "upgrade", "/keel:upgrade")
        url = create_pull_request(repo, branch, title, body, "upgrade")
    except Stop as stop:
        raise Stop(f"{stop}; {left_behind(root, repo, ticket, number, branch)}") from None
    print(f"DONE upgrade: opened {url} from {branch}")
    raise Wait(f"TODO merge: {url}, then run /keel:upgrade to install it")


def claude_run(args, cwd):
    """Run claude with args in cwd, no shell, for at most CLAUDE_TIMEOUT seconds; return (exit code, stdout, stderr)."""
    done = subprocess.run(["claude", *args], cwd=cwd, capture_output=True, text=True, errors="replace", check=False, timeout=CLAUDE_TIMEOUT)
    return done.returncode, done.stdout, done.stderr


def claude(root, *args):
    """Run one claude command in root; raise Stop when it cannot run, times out, or fails."""
    try:
        code, _, err = claude_run(list(args), root)
    except OSError as error:
        raise Stop(f"FAIL sync: cannot run claude: {error.strerror}") from None
    except subprocess.TimeoutExpired:
        raise Stop(f"FAIL sync: claude {' '.join(args[:3])} did not finish within {CLAUDE_TIMEOUT} s") from None
    if code != 0:
        raise Stop(f"FAIL sync: claude {' '.join(args[:3])} failed: {shown(err.encode('utf-8'))}")


def checkout_settings(root):
    """Return the checkout's settings.json text, decoded with no newline translation, or None when it cannot be read."""
    try:
        return (root / SETTINGS).read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def restore_settings(root, head, pristine):
    """Give the checkout's settings.json HEAD's copy back, line ends included, when it held HEAD's bytes before claude ran or now holds HEAD's JSON.

    head is HEAD's text of the file, None when HEAD has none; pristine tells whether the file held
    HEAD's bytes before claude ran, so no change of the user's is lost. Any other change stays, and
    the index is never touched.
    """
    if head is not None and (pristine or setup.same_settings(checkout_settings(root), head)):
        git(root, "restore", "--worktree", "--source=HEAD", "--", SETTINGS, step="sync")


def plugins_root():
    """Return the folder where Claude Code keeps installed plugins: $CLAUDE_CODE_PLUGIN_CACHE_DIR when set, else ~/.claude/plugins."""
    found = os.environ.get("CLAUDE_CODE_PLUGIN_CACHE_DIR")
    return Path(found) if found else Path.home() / ".claude" / "plugins"


def install_path(root):
    """Return the folder of keel@keel installed at project scope for the checkout root, as installed_plugins.json records it; None when no entry does."""
    try:
        entries = json.loads((plugins_root() / "installed_plugins.json").read_text(encoding="utf-8"))["plugins"][project_files.PLUGIN]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    project = root.resolve()
    for entry in entries if isinstance(entries, list) else ():
        if (
            isinstance(entry, dict)
            and entry.get("scope") == "project"
            and isinstance(entry.get("projectPath"), str)
            and isinstance(entry.get("installPath"), str)
            and Path(entry["projectPath"]).resolve() == project
        ):
            return Path(entry["installPath"])
    return None


def check_install(root, pin):
    """Raise Stop unless the files of the Keel installed for the checkout root hash to the tree of the commit pin.

    The entry's version or commit field is only a claim; the files are what run. One gh call and
    one hash of the installed files.
    """
    try:
        tree = gh_json("sync", "api", f"repos/{KEEL}/git/commits/{pin}")["tree"]["sha"]
    except (KeyError, TypeError):
        tree = None
    path = install_path(root)
    if tree is None or path is None or not path.is_dir() or plugin_tree(path, "sync") != tree:
        raise Stop(f"FAIL sync: the installed Keel is not {pin}")


def sync(root, pin, yes):
    """Install Keel at the full hash pin on this machine once the owner says yes, the approval code yes, leaving the checkout as it was.

    marketplace add rewrites the checkout's settings.json, so on every exit of the two claude
    commands, success, failure, timeout, or interrupt, restore_settings gives it HEAD's copy back when no
    change of the user's is in it. When that restore fails after claude failed, the FAIL line says
    to restore the file by hand. Once marketplace add passes, a DONE line says so, and every later
    FAIL says the marketplace is already at the pin. DONE sync only once the installed files hash
    to the pin's tree.
    """
    code = approval_code("sync", pin)
    if yes is None:
        raise Wait(f"ASK sync: install Keel {pin} on this machine, approval code {code}")
    if yes != code:
        raise Stop("FAIL sync: what /keel:upgrade would install changed since you said yes; run /keel:upgrade again")
    head = file_at(root, "HEAD", SETTINGS, "sync")
    before = checkout_settings(root)
    pristine = head is not None and before is not None and blob_hash(before) == git(root, "rev-parse", f"HEAD:{SETTINGS}", step="sync").strip()
    left = f"Keel's marketplace is already at {pin}; run /keel:upgrade again"
    moved, failed = False, None
    try:
        claude(root, "plugin", "marketplace", "add", f"{KEEL}#{pin}", "--scope", "project")
        moved = True
        print(f"DONE marketplace: Keel's marketplace on this machine is at {pin}")
        claude(root, "plugin", "update", "keel@keel", "--scope", "project")
    except Stop as stop:
        failed = stop
        raise
    finally:
        try:
            restore_settings(root, head, pristine)
        except Stop as stop:
            failed = Stop(f"{failed or stop}; restore {SETTINGS} by hand")
        if failed is not None:
            raise Stop(f"{failed}; {left}" if moved else str(failed)) from None
    try:
        check_install(root, pin)
    except Stop as stop:
        raise Stop(f"{stop}; {left}") from None
    print(f"DONE sync: installed Keel {pin} on this machine")
    raise Wait("TODO reload: type /reload-plugins")


def decide(root, repo, pins, installed, tag, release, yes):
    """Upgrade the pins, sync this machine, or pass, judged by ancestry alone; nothing moves back or off main.

    An upgrade pull request when the newest release is ahead of a pin and behind none; else, with
    both pins equal, a sync when they are ahead of the installed Keel. One compare call per pin,
    then at most two more.
    """
    pinned = list(dict.fromkeys((pins.settings, pins.caller)))
    against = {pin: compare(pin, release, "pins") for pin in pinned}
    for pin, where in against.items():
        if where == "diverged":
            raise Stop(f"FAIL pins: {pin} and the newest release {tag} at {release} have diverged; move the pins by hand")
    if "ahead" in against.values() and "behind" not in against.values():
        upgrade(root, repo, pins, installed, tag, release, yes)
        return
    if len(pinned) == 2:
        raise Stop(f"FAIL pins: {SETTINGS} pins {pins.settings} and {CALLER} pins {pins.caller}; make them equal by hand, then run /keel:upgrade again")
    pin = pinned[0]
    where = compare(installed, pin, "sync")
    if where == "identical":
        print(f"PASS upgrade: Keel {pin} installed and pinned, {'the' if pin == release else 'ahead of the'} newest release {tag}")
        return
    if where != "ahead":
        state = "is newer than" if where == "behind" else "has diverged from"
        raise Stop(f"FAIL sync: the installed Keel {installed} {state} the pins {pin}; /keel:upgrade never moves a machine to an older commit")
    if not on_main(pin, "sync"):
        raise Stop(f"FAIL sync: the pins {pin} are not on Keel's main")
    sync(root, pin, yes)


def main(argv=None):
    """Run every step in order and return the exit code."""
    parser = argparse.ArgumentParser(prog="upgrade.py", description="Move the project to the newest Keel release.")
    parser.add_argument("--yes", metavar="CODE", help="the approval code of the ASK line the owner said yes to")
    parser.add_argument("--root", default=".", help="the project's checkout (default: .)")
    args = parser.parse_args(argv)
    root = setup.ROOT = Path(args.root)
    try:
        repo = check_repo(target_repo(root), admin=False, command="/keel:upgrade")
        pins = read_pins(repo)
        tag, release = newest_release()
        installed = installed_commit(root, release, pins)
        print(f"PASS installed: Keel {installed}")
        print(f"PASS release: {tag} at {release}, on Keel's main")
        print(
            f"PASS pins: settings at {pins.settings}, caller at {pins.caller}, {'equal' if pins.settings == pins.caller else 'not equal'}; "
            f"installed Keel {installed} {relation(installed, pins)}; newest release {tag} at {release} {relation(release, pins)}"
        )
        decide(root, repo, pins, installed, tag, release, args.yes)
    except Wait as wait:
        print(wait)
        return 1
    except Stop as stop:
        print(stop)
        return 2
    except keel_config.ConfigError as error:
        print(f"FAIL config: {'; '.join(str(error).splitlines())}")
        return 2
    except (KeyError, IndexError, TypeError, AttributeError, ValueError) as error:
        print(f"FAIL {setup.STEP}: gh answered without the expected fields ({type(error).__name__}: {error})")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
