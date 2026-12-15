"""Read the symbolic links of a commit, and find the changed paths behind a harness link.

A file that a harness link points at is what the harness loads: with CLAUDE.md -> AGENTS.md,
an edit of AGENTS.md changes CLAUDE.md. Both check_pr.py and review_panel.py use this, so the
two checks agree on which paths are harness (SPEC section 4.2). Standard library only.
"""

import posixpath
import subprocess

import keel_config

# Linux stops after 40 links in one path lookup (MAXSYMLINKS): a name that needs more opens nothing.
MAX_FOLLOWS = 40
# A changed path with more names than this through links counts as harness, so links that
# multiply names end with the safe answer instead of unbounded work.
MAX_NAMES = 4096


def git(repo_dir, args, stdin=None):
    """Run git in repo_dir and return its standard output as bytes; raise ValueError when it fails."""
    result = subprocess.run(["git", "-C", repo_dir, *args], input=stdin, capture_output=True, check=False)
    if result.returncode != 0:
        raise ValueError(f"git {args[0]} failed: {result.stderr.decode('utf-8', 'replace').strip()}")
    return result.stdout


def resolve(link, links):
    """Return the repository path that opening link reaches, following links as the file system does.

    links maps the folded path of each link in the commit to its target. Each name is looked up in
    turn, so a folder link is followed before a later "..", and a link to a link is followed to its
    end. Return None when a target is empty or absolute, leaves the repository, or needs more than
    MAX_FOLLOWS links.
    """
    done, pending, follows = [], link.split("/"), 0
    while pending:
        part = pending.pop(0)
        if part in ("", "."):
            continue
        if part == "..":
            if not done:
                return None
            done.pop()
            continue
        done.append(part)
        target = links.get(keel_config.fold("/".join(done)))
        if target is not None:
            follows += 1
            if follows > MAX_FOLLOWS or not target or target.startswith("/"):
                return None
            done.pop()
            pending = target.split("/") + pending
    return "/".join(done) or "."


def link_targets(repo_dir, rev):
    """Return the set of (link, target) pairs of every symbolic link in commit rev whose target is inside it.

    Names and targets that are not UTF-8 decode with replacement characters, as check_pr.py decodes
    changed paths, so a target and the paths under it compare equal.
    """
    if rev.startswith("-"):
        raise ValueError(f"{rev}: not a git revision")
    links = []
    for entry in git(repo_dir, ["ls-tree", "-r", "-z", "--full-tree", rev]).split(b"\0"):
        if entry:
            meta, path = entry.split(b"\t", 1)
            mode, _, name = meta.decode("ascii").split(" ")
            if mode == keel_config.SYMLINK_MODE:
                links.append((path.decode("utf-8", "replace"), name))
    if not links:
        return set()
    batch = git(repo_dir, ["cat-file", "--batch"], "".join(f"{name}\n" for _, name in links).encode("ascii"))
    targets = {}
    for link, _ in links:
        header, batch = batch.split(b"\n", 1)
        size = int(header.split(b" ")[2])
        targets[keel_config.fold(link)] = batch[:size].decode("utf-8", "replace")
        batch = batch[size + 1:]
    return {(link, resolved) for link, _ in links if (resolved := resolve(link, targets)) is not None}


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


def has_harness_name(path, pairs, is_harness):
    """Return whether is_harness says a name of path through at most MAX_FOLLOWS links is harness.

    A path with more than MAX_NAMES such names counts as harness.
    """
    seen, names = set(), {path}
    for follows in range(MAX_FOLLOWS + 1):
        names -= seen
        if not names:
            return False
        seen |= names
        if len(seen) > MAX_NAMES or any(is_harness(name) for name in names):
            return True
        if follows < MAX_FOLLOWS:
            names = {found for name in names for link, target in pairs if (found := alias(name, link, target)) is not None}
    return False


def behind_harness_links(paths, pairs, is_harness):
    """Return the paths with a name through links that is_harness says is harness.

    With .github -> ci, the path ci/workflows/x.yml is .github/workflows/x.yml through the link. Names
    chain: with ci/workflows -> ../wf as well, wf/x.yml is also .github/workflows/x.yml.
    """
    return {path for path in paths if has_harness_name(path, pairs, is_harness)}
