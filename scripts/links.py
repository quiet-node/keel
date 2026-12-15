"""Read the symbolic links of a commit, and find the changed paths behind a harness link.

A file that a harness link points at is what the harness loads: with CLAUDE.md -> AGENTS.md,
an edit of AGENTS.md changes CLAUDE.md. Both check_pr.py and review_panel.py use this, so the
two checks agree on which paths are harness (SPEC section 4.2). Standard library only.
"""

import subprocess

import keel_config

# Linux stops after 40 links in one path lookup (MAXSYMLINKS): a name that needs more opens nothing.
MAX_FOLLOWS = 40
# The most names of one path, and the most lookups for one link's target, that the checks follow.
# Links that multiply names, such as two links to a shared parent, are followed shallowest first up
# to this bound, so every name a reader is likely to use is checked and no change is blocked.
MAX_NAMES = 4096


def git(repo_dir, args, stdin=None):
    """Run git in repo_dir and return its standard output as bytes; raise ValueError when it fails."""
    result = subprocess.run(["git", "-C", repo_dir, *args], input=stdin, capture_output=True, check=False)
    if result.returncode != 0:
        raise ValueError(f"git {args[0]} failed: {result.stderr.decode('utf-8', 'replace').strip()}")
    return result.stdout


def resolve(link, links):
    """Return every repository path that opening link may reach, following links as the file system does.

    links maps the folded path of each link in the commit to the (path, target) pairs of the links
    with that folded path. Each name is looked up in turn, so a folder link is followed before a
    later "..", and a link to a link is followed to its end. A name that equals a link's name only in
    another case or normal form, or only after replacement decoding, may open that link or a folder,
    so both ways are followed. A way ends unreached when a target is empty or absolute, leaves the
    repository, or needs more than MAX_FOLLOWS links. The way that treats a name as a folder is taken
    before the ways that follow a link of another case, so a looping link cannot use up the
    MAX_NAMES lookups before the plain way is reached; following stops after MAX_NAMES lookups.
    """
    reached, ways, lookups = set(), [((), tuple(link.split("/")), 0)], 0
    while ways:
        done, pending, follows = ways.pop()
        if not pending:
            reached.add("/".join(done) or ".")
            continue
        lookups += 1
        if lookups > MAX_NAMES:
            break
        part, rest = pending[0], pending[1:]
        if part in ("", "."):
            ways.append((done, rest, follows))
        elif part == "..":
            if done:
                ways.append((done[:-1], rest, follows))
        else:
            path = "/".join((*done, part))
            found = links.get(keel_config.fold(path), [])
            if follows < MAX_FOLLOWS:
                for _, target in found:
                    if target and not target.startswith("/"):
                        ways.append((done, tuple(target.split("/")) + rest, follows + 1))
            if all(name != path for name, _ in found) or "\ufffd" in path:
                ways.append(((*done, part), rest, follows))
    return reached


def link_targets(repo_dir, rev):
    """Return the set of (link, target) pairs of every symbolic link in commit rev whose target is inside it.

    Names and targets that are not UTF-8 decode with replacement characters, as check_pr.py decodes
    changed paths, so a target and the paths under it compare equal. A target ends at its first NUL
    byte, as git checks it out.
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
        target = batch[:size].split(b"\0", 1)[0].decode("utf-8", "replace")
        targets.setdefault(keel_config.fold(link), []).append((link, target))
        batch = batch[size + 1:]
    return {(link, reached) for link, _ in links for reached in resolve(link, targets)}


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

    Names are checked by the number of links they pass, then shortest first, up to MAX_NAMES names.
    """
    seen, names = set(), {path}
    for follows in range(MAX_FOLLOWS + 1):
        names = sorted(names - seen, key=lambda name: (len(name), name))[: MAX_NAMES - len(seen)]
        if not names:
            return False
        seen.update(names)
        if any(is_harness(name) for name in names):
            return True
        if follows < MAX_FOLLOWS:
            names = {found for name in names for link, target in pairs if (found := alias(name, link, target)) is not None}
    return False


def behind(path, pairs, harness_links):
    """Return whether path is at or under the target of a link in harness_links."""
    return any(link in harness_links and alias(path, link, target) is not None for link, target in pairs)


def behind_harness_links(paths, pairs, is_harness):
    """Return the paths that is_harness makes harness through links.

    A path is harness when one of its names through links is harness: with .github -> ci, the path
    ci/workflows/x.yml is .github/workflows/x.yml. It is also harness when it is at or under the
    target of a harness link, whatever its longer names match: a link with a harness name, or a link
    at or under the target of a harness link. With hooks/lib -> ../scripts/lib and the glob hooks/*,
    scripts/lib/x.sh is harness.
    """
    harness_links = {link for link, _ in pairs if has_harness_name(link, pairs, is_harness)}
    while grown := {link for link, _ in pairs if link not in harness_links and behind(link, pairs, harness_links)}:
        harness_links |= grown
    return {path for path in paths if has_harness_name(path, pairs, is_harness) or behind(path, pairs, harness_links)}
