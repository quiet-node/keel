"""Read the symbolic links of a commit, and find the changed paths behind a harness link.

A file that a harness link points at is what the harness loads: with CLAUDE.md -> AGENTS.md,
an edit of AGENTS.md changes CLAUDE.md. Both check_pr.py and review_panel.py use this, so the
two checks agree on which paths are harness (SPEC section 4.2). Standard library only.
"""

import posixpath
import subprocess

import keel_config


def git(repo_dir, args, stdin=None):
    """Run git in repo_dir and return its standard output as bytes; raise ValueError when it fails."""
    result = subprocess.run(["git", "-C", repo_dir, *args], input=stdin, capture_output=True, check=False)
    if result.returncode != 0:
        raise ValueError(f"git {args[0]} failed: {result.stderr.decode('utf-8', 'replace').strip()}")
    return result.stdout


def resolve(link, target):
    """Return the repository path a link's target names, or None when it leaves the repository."""
    if target.startswith("/"):
        return None
    resolved = posixpath.normpath(posixpath.join(posixpath.dirname(link), target))
    return None if resolved == ".." or resolved.startswith("../") else resolved


def link_targets(repo_dir, rev):
    """Return the set of (link, target) pairs of every symbolic link in commit rev whose target is inside it."""
    if rev.startswith("-"):
        raise ValueError(f"{rev}: not a git revision")
    links = []
    for entry in git(repo_dir, ["ls-tree", "-r", "-z", "--full-tree", rev]).split(b"\0"):
        if entry:
            meta, path = entry.split(b"\t", 1)
            mode, _, name = meta.decode("ascii").split(" ")
            if mode == keel_config.SYMLINK_MODE:
                links.append((path.decode("utf-8", "surrogateescape"), name))
    if not links:
        return set()
    batch = git(repo_dir, ["cat-file", "--batch"], "".join(f"{name}\n" for _, name in links).encode("ascii"))
    pairs = set()
    for link, _ in links:
        header, batch = batch.split(b"\n", 1)
        size = int(header.split(b" ")[2])
        target = batch[:size].decode("utf-8", "surrogateescape")
        batch = batch[size + 1:]
        resolved = resolve(link, target)
        if resolved is not None:
            pairs.add((link, resolved))
    return pairs


def alias(path, link, target):
    """Return the path that names path through link, or None when path is not at or under target."""
    folded, folded_target = keel_config.fold(path), keel_config.fold(target)
    if folded == folded_target:
        return link
    if folded_target == ".":
        return f"{link}/{path}"
    if folded.startswith(folded_target + "/"):
        return link + folded[len(folded_target):]
    return None


def behind_harness_links(paths, pairs, is_harness):
    """Return the paths at or under a link's target whose name through that link is_harness says is harness.

    With .github -> ci, the path ci/workflows/x.yml is .github/workflows/x.yml through the link.
    """
    return {
        path
        for path in paths
        for link, target in pairs
        if (name := alias(path, link, target)) is not None and is_harness(name)
    }
