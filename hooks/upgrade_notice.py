#!/usr/bin/env python3
"""SessionStart hook: add one line to the session's context when the project should run /keel:upgrade.

The line is `This project uses Keel <pin>. Run /keel:upgrade.` when the installed Keel, the files
under CLAUDE_PLUGIN_ROOT hashed as /keel:upgrade hashes them, is not the tree of the commit the
checkout's .claude/settings.json pins, else `Keel <tag> is out. Run /keel:upgrade.` when Keel's
newest release is ahead of that pin. Otherwise, and on any failure, the hook prints nothing.

It reads the checkout's .claude/settings.json and the plugin root, and writes nothing. GitHub's
API is asked unauthenticated, each request for at most BUDGET seconds. Exit 0 always.
"""

import json
import os
import sys
import urllib.request
from pathlib import Path

sys.dont_write_bytecode = True  # importing upgrade.py writes no __pycache__ into the plugin root
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "upgrade"))

import upgrade  # noqa: E402

API = f"https://api.github.com/repos/{upgrade.KEEL}"
BUDGET = 2.0  # seconds the requests of one run may take
CAP = 1 << 20  # bytes one answer may hold


def get(path):
    """Return the JSON GitHub's API answers for Keel's path, asked unauthenticated; raise on any failure or an answer over CAP bytes."""
    request = urllib.request.Request(f"{API}/{path}", headers={"Accept": "application/vnd.github+json", "User-Agent": "keel-upgrade-notice"})
    with urllib.request.urlopen(request, timeout=BUDGET) as answer:
        data = answer.read(CAP + 1)
    if len(data) > CAP:
        raise ValueError(f"GitHub answered more than {CAP} bytes")
    return json.loads(data)


def newest_release():
    """Return (tag, commit) of Keel's newest release, its tag read through git/ref/tags and peeled to a commit."""
    tag = upgrade.tag_name(get("releases/latest")["tag_name"], "notice")
    target = get(f"git/ref/tags/{tag}")["object"]
    if target["type"] == "tag":
        target = get(f"git/tags/{upgrade.full_sha(target['sha'], 'the tag object', 'notice')}")["object"]
    if target["type"] != "commit":
        raise ValueError(f"tag {tag} does not point at a commit")
    return tag, upgrade.full_sha(target["sha"], "the release", "notice")


def notice(project, plugin_root):
    """Return the line for the session, or None when none applies; raise on any failure."""
    pin = upgrade.settings_pin((Path(project) / upgrade.SETTINGS).read_text(encoding="utf-8"))
    tree = upgrade.full_sha(get(f"git/commits/{pin}")["tree"]["sha"], "the pin's tree", "notice")
    if upgrade.plugin_tree(plugin_root, "notice") != tree:
        return f"This project uses Keel {pin[:7]}. Run /keel:upgrade."
    tag, release = newest_release()
    if get(f"compare/{pin}...{release}?per_page=1")["status"] == "ahead":
        return f"Keel {tag} is out. Run /keel:upgrade."
    return None


def main():
    """Print the SessionStart output carrying the line notice returns; print nothing on any failure."""
    try:
        project = os.environ.get("CLAUDE_PROJECT_DIR") or json.load(sys.stdin)["cwd"]
        line = notice(project, os.environ["CLAUDE_PLUGIN_ROOT"])
    except Exception:
        return
    if line:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": line}}))


if __name__ == "__main__":
    main()
