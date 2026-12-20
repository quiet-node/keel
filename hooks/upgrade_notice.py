#!/usr/bin/env python3
"""SessionStart hook: add one line to the session's context when the project should run /keel:upgrade.

The line is `This project's two Keel pins differ. Run /keel:upgrade.` when the checkout's caller,
.github/workflows/keel-pr-check.yml, pins Keel at another commit than .claude/settings.json;
without a caller that check is skipped, and a caller that does not pin Keel once at a full hash
leaves the hook silent. Else it is `This project uses Keel <pin>. Run /keel:upgrade.` when the installed Keel, the files
under CLAUDE_PLUGIN_ROOT hashed as /keel:upgrade hashes them, is not the tree of the commit the
checkout's .claude/settings.json pins, else `Keel <tag> is out. Run /keel:upgrade.` when Keel's
newest release is ahead of that pin. Otherwise, and on any failure to look up or check, the hook prints nothing; a cache that cannot be written does not silence the line.

It reads the checkout's .claude/settings.json and caller, the plugin root, and its cache in
CLAUDE_PLUGIN_DATA. It writes its cache there and, while it hashes the plugin root, a temporary
git object database under the system temporary folder, removed before it exits; it writes
nothing else. GitHub's API is asked unauthenticated, and the
lookup of its answers ends within BUDGET seconds. The cache keeps the newest release for RELEASE_TTL
seconds, and a commit's tree and a compare of two full hashes, which never change, without
expiry; with no CLAUDE_PLUGIN_DATA nothing is cached. Exit 0 always.
"""

import contextlib
import json
import os
import sys
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

sys.dont_write_bytecode = True  # importing upgrade.py writes no __pycache__ into the plugin root
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "upgrade"))

try:
    import upgrade  # noqa: E402
except Exception:  # a Keel or a Python the hook cannot import: stay silent
    sys.exit(0)

API = "https://api.github.com/repos"
BUDGET = 2.0  # seconds the whole lookup of one run may take
CAP = 1 << 20  # bytes one answer or the cache file may hold
CACHE = "upgrade-notice.json"  # the cache file in CLAUDE_PLUGIN_DATA
RELEASE_TTL = 24 * 60 * 60  # seconds the newest release stays cached
KEPT = 32  # entries the cache keeps, the newest


def get(path, deadline):
    """Return the JSON GitHub's API answers for Keel's path, asked unauthenticated with the time left before the monotonic deadline; raise on any failure or an answer over CAP bytes."""
    left = deadline - time.monotonic()
    if left <= 0:
        raise TimeoutError(f"no time left of {BUDGET} s")
    request = urllib.request.Request(f"{API}/{upgrade.KEEL}/{path}", headers={"Accept": "application/vnd.github+json", "User-Agent": "keel-upgrade-notice"})
    with urllib.request.urlopen(request, timeout=left) as answer:
        data = answer.read(CAP + 1)
    if len(data) > CAP:
        raise ValueError(f"GitHub answered more than {CAP} bytes")
    return json.loads(data)


def load(path):
    """Return the cache file at path as a dict; {} when path is None or the file is missing, over CAP bytes, or not a JSON object."""
    try:
        with open(path, "rb") as file:
            cache = json.loads(file.read(CAP + 1))
    except (OSError, TypeError, ValueError):
        return {}
    return cache if isinstance(cache, dict) else {}


def save(path, cache):
    """Write the newest KEPT entries of cache to path whole or not at all: a temporary file in its folder, then a rename."""
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=f".{CACHE}.")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as file:
            json.dump(dict(list(cache.items())[-KEPT:]), file)
        os.replace(temporary, path)
    finally:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(temporary)


def cached(cache, key, check, ask):
    """Return check(cache[key]); when that raises, return check(ask()) and cache it as the newest entry.

    check returns the value it accepts and raises on any other, so no value from the cache file
    or from GitHub reaches a URL path or the session unchecked.
    """
    try:
        return check(cache[key])
    except Exception:
        value = check(ask())
        cache.pop(key, None)
        cache[key] = value
        return value


def sha(value):
    """Return value when it is a full 40-character hash; raise otherwise."""
    return upgrade.full_sha(value, "a hash", "notice")


def status(value):
    """Return value when it is a status the compare API answers; raise otherwise."""
    if value not in upgrade.STATUSES:
        raise ValueError(f"{value!r} is not a compare status")
    return value


def newest_release(now, deadline):
    """Return [now, tag, commit] of Keel's newest release, its tag read through git/ref/tags and peeled to a commit."""
    tag = upgrade.tag_name(get("releases/latest", deadline)["tag_name"], "notice")
    target = get(f"git/ref/tags/{tag}", deadline)["object"]
    if target["type"] == "tag":
        target = get(f"git/tags/{sha(target['sha'])}", deadline)["object"]
    if target["type"] != "commit":
        raise ValueError(f"tag {tag} does not point at a commit")
    return [now, tag, target["sha"]]


def notice(project, installed, cache, now, deadline):
    """Return the line for the session, or None when none applies; raise on any failure.

    installed is the tree hash of the installed Keel, hashed before the lookup starts.
    """
    pin = upgrade.settings_pin((Path(project) / upgrade.SETTINGS).read_text(encoding="utf-8"))
    with contextlib.suppress(FileNotFoundError):
        if upgrade.caller_pin((Path(project) / upgrade.CALLER).read_text(encoding="utf-8")) != pin:
            return "This project's two Keel pins differ. Run /keel:upgrade."
    tree = cached(cache, f"tree {pin}", sha, lambda: get(f"git/commits/{pin}", deadline)["tree"]["sha"])
    if installed != tree:
        return f"This project uses Keel {pin[:7]}. Run /keel:upgrade."

    def fresh(release):
        """Return release when it was asked less than RELEASE_TTL seconds before now and holds a safe tag and a full hash; raise otherwise."""
        asked, tag, commit = release
        if not 0 <= now - asked < RELEASE_TTL:
            raise ValueError("the cached release has expired")
        return [asked, upgrade.tag_name(tag, "notice"), sha(commit)]

    _, tag, release = cached(cache, "release", fresh, lambda: newest_release(now, deadline))
    if cached(cache, f"compare {pin}...{release}", status, lambda: get(f"compare/{pin}...{release}?per_page=1", deadline)["status"]) == "ahead":
        return f"Keel {tag} is out. Run /keel:upgrade."
    return None


def main():
    """Print the SessionStart output carrying the line notice returns; print nothing on any failure to look up or check or past BUDGET seconds; a cache that cannot be written does not silence the line.

    The installed Keel is hashed first, in this thread, because that is local and fast and its
    temporary git directory must always be removed. notice then runs in a daemon thread that main
    waits for at most BUDGET seconds, so a wait no socket timeout bounds, such as a DNS lookup,
    cannot hold the session. A run cut short leaves the cache as it was. A cache that cannot be written costs the next run its answers, never the line.
    """
    found = []

    def run(project, installed, cache):
        """Append the line notice returns to found; append nothing when it raises."""
        with contextlib.suppress(Exception):
            found.append(notice(project, installed, cache, time.time(), time.monotonic() + BUDGET))

    try:
        data = os.environ.get("CLAUDE_PLUGIN_DATA")
        path = Path(data) / CACHE if data else None
        cache = load(path)
        before = dict(cache)
        project = os.environ.get("CLAUDE_PROJECT_DIR") or json.load(sys.stdin)["cwd"]
        installed = upgrade.plugin_tree(os.environ["CLAUDE_PLUGIN_ROOT"], "notice")
        worker = threading.Thread(target=run, args=(project, installed, cache), daemon=True)
        worker.start()
        worker.join(BUDGET)
        if worker.is_alive():
            return
        if path and cache != before:
            with contextlib.suppress(OSError):
                save(path, cache)
    except Exception:
        return
    if found and found[0]:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": found[0]}}))


if __name__ == "__main__":
    main()
