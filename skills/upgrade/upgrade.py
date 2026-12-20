#!/usr/bin/env python3
"""Move the project whose checkout is --root to the newest Keel release.

Python 3.13 or later, standard library only.
"""

import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "setup"))  # setup's helpers, reused by import

import setup  # noqa: E402
from setup import git  # noqa: E402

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
