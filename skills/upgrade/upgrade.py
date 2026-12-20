#!/usr/bin/env python3
"""Move the project whose checkout is --root to the newest Keel release.

Python 3.13 or later, standard library only.
"""

import argparse
import difflib
import json
import os
import re
import sys
import tempfile
import tomllib
from pathlib import Path
from typing import NamedTuple

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "setup"))  # setup's helpers, reused by import

import keel_config  # noqa: E402
import project_files  # noqa: E402
import setup  # noqa: E402
from setup import CALLER, FULL_SHA, KEEL_TOML, KEEL_WORKFLOW, SETTINGS, USES, ZEROS, NotFound, Stop, Wait, check_repo, file_on, gh_json, git, target_repo  # noqa: E402

PLUGIN_ROOT = Path(__file__).resolve().parents[2]  # the installed Keel
KEEL = "quiet-node/keel"
KEEL_REPO = {"full_name": KEEL}  # Keel's repository, as setup.file_on takes it
CALLER_TEMPLATE = "skills/pr-check/keel-pr-check.yml"  # the caller, with zeros for the pin, in Keel's tree
STATUSES = ("ahead", "behind", "identical", "diverged")  # where the compare API puts its head against its base
TAG = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*", re.ASCII)  # a tag name safe in a URL path, refused when it holds ..
# The files that the hash of an installed copy leaves out: what Claude Code adds beside the plugin, and Python's bytecode.
UNHASHED = (":(exclude).in_use", ":(exclude).orphaned_at", ":(exclude,glob)**/__pycache__/**")


def isolated_env(**extra):
    """Return an environment of PATH, git config cut off from every user and system file, and extra.

    So no setting of the user's, such as an excludes file, a url.insteadOf, or a filter, changes
    what git reads or fetches.
    """
    return {"PATH": os.environ.get("PATH", os.defpath), "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1", **extra}


def plugin_tree(root):
    """Return the git tree hash of the files under root, the tree a commit of exactly those files has.

    The object database and index are temporary, so nothing is written under root. Ignored files
    count, since an install copies them, and UNHASHED does not. O(size of the files).
    """
    with tempfile.TemporaryDirectory() as tmp:
        env = isolated_env(GIT_DIR=str(Path(tmp) / "git"), GIT_INDEX_FILE=str(Path(tmp) / "index"))
        git(tmp, "init", "--quiet", "--bare", step="installed", env=env)
        options = ("-c", "core.autocrlf=false", "-c", f"core.excludesFile={os.devnull}", f"--work-tree={root}")
        git(root, *options, "add", "-A", "-f", "--", ".", *UNHASHED, step="installed", env=env)
        return git(root, *options, "write-tree", step="installed", env=env).strip()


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


def tag_commit(tag, step):
    """Return the commit Keel's tag names, peeling an annotated tag; None when Keel has no such tag.

    The tag is read through git/ref/tags, which a branch of the same name cannot shadow.
    """
    if not isinstance(tag, str) or not TAG.fullmatch(tag) or ".." in tag:
        raise Stop(f"FAIL {step}: {tag!r} is not a tag name Keel uses")
    try:
        target = gh_json(step, "api", f"repos/{KEEL}/git/ref/tags/{tag}", missing_ok=True)["object"]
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


def read_pins(repo):
    """Return the Pins of the default branch; raise Stop unless the caller exists and both pins are full hashes."""
    default = repo["default_branch"]
    caller = file_on(repo, CALLER, default, "pins")
    if caller is None:
        raise Stop(f"FAIL pins: no caller on {default}; run /keel:setup first")
    settings = file_on(repo, SETTINGS, default, "pins")
    ref = None if settings is None else setup.pinned_ref(settings)
    if not isinstance(ref, str) or not FULL_SHA.fullmatch(ref):
        raise Stop(f"FAIL pins: {SETTINGS} on {default} must pin Keel at a full 40-character commit hash (extraKnownMarketplaces.keel.source.ref)")
    calls = [ref.partition("@")[2] for ref in USES.findall(caller) if ref.partition("@")[0] == KEEL_WORKFLOW]
    if len(calls) != 1 or not FULL_SHA.fullmatch(calls[0]):
        raise Stop(f"FAIL pins: {CALLER} on {default} must call {KEEL_WORKFLOW} once, at a full 40-character commit hash")
    return Pins(settings, caller, ref, calls[0])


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


def release_files(keel_text, release):
    """Return (caller text, keel.toml text) as the release writes them: its caller pinned at itself, and keel.toml migrated by its code."""
    try:
        migrated = keel_config.migrate_text(keel_text.encode("utf-8")).decode("utf-8")
    except ValueError as error:
        raise Stop(f"FAIL upgrade: cannot write the migrated {KEEL_TOML}: {error}") from None
    return setup.caller_text(release), migrated


def upgrade(repo, pins, installed, tag, release, yes):
    """Show, then on the owner's yes open, the pull request that moves both pins to the release.

    It sets the settings pin, keeping every other key, replaces the whole caller with the
    release's, and rewrites keel.toml when the release's migration changes it. The pull request
    must pass the required check, so its files are all rules paths or none are.
    """
    default = repo["default_branch"]
    keel_text = file_on(repo, KEEL_TOML, default, "upgrade")
    if keel_text is None:
        raise Stop(f"FAIL upgrade: no {KEEL_TOML} on {default}; run /keel:setup first")
    owners, globs = base_config(keel_text, default)
    check_old_caller(pins)
    try:
        settings = project_files.pin_settings(pins.settings_text, release)
    except ValueError as error:
        raise Stop(f"FAIL upgrade: {SETTINGS} on {default} {error}; fix it by hand") from None
    caller, migrated = release_files(keel_text, release)
    base = {SETTINGS: pins.settings_text, CALLER: pins.caller_text, KEEL_TOML: keel_text}
    files = {path: text for path, text in {SETTINGS: settings, CALLER: caller, KEEL_TOML: migrated}.items() if text != base[path]}
    rules = [keel_config.matches(path, globs) for path in files]
    if any(rules) and not all(rules):
        raise Stop(f"FAIL pins: add {SETTINGS} and {CALLER} to paths.rules first; the required check refuses a pull request that changes a rules path beside other files")
    old = " and ".join(dict.fromkeys((pins.settings, pins.caller)))
    if not yes:
        for path, text in files.items():
            print_diff(path, base[path], text)
        raise Wait(f"ASK upgrade: move Keel from {old} to {tag} ({release})")


def sync(pin, yes):
    """Install Keel at pin on this machine once the owner says yes."""
    if not yes:
        raise Wait(f"ASK sync: install Keel {pin} on this machine")


def decide(repo, pins, installed, tag, release, yes):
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
        upgrade(repo, pins, installed, tag, release, yes)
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
    sync(pin, yes)


def main(argv=None):
    """Run every step in order and return the exit code."""
    parser = argparse.ArgumentParser(prog="upgrade.py", description="Move the project to the newest Keel release.")
    parser.add_argument("--yes", action="store_true", help="the owner said yes to what the last run asked")
    parser.add_argument("--root", default=".", help="the project's checkout (default: .)")
    args = parser.parse_args(argv)
    root = setup.ROOT = Path(args.root)
    try:
        repo = check_repo(target_repo(root))
        pins = read_pins(repo)
        tag, release = newest_release()
        installed = installed_commit(root, release, pins)
        print(f"PASS installed: Keel {installed}")
        print(f"PASS release: {tag} at {release}, on Keel's main")
        print(
            f"PASS pins: settings at {pins.settings}, caller at {pins.caller}, {'equal' if pins.settings == pins.caller else 'not equal'}; "
            f"installed Keel {installed} {relation(installed, pins)}; newest release {tag} at {release} {relation(release, pins)}"
        )
        decide(repo, pins, installed, tag, release, args.yes)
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
