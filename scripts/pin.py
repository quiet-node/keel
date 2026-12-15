#!/usr/bin/env python3
"""Check and move the commit hash a project pins Keel's reusable workflows to.

A project calls Keel with `uses: <keel-repo>/.github/workflows/<name>.yml@<hash>` in its own
.github/workflows/*.yml and *.yaml files. Only a full 40-character lowercase commit hash is allowed
after the `@`, so Keel cannot change what judges the project's pull requests without a pull request
in the project.

  pin.py check <project-dir>            every Keel reference carries one and the same full hash
  pin.py move <project-dir> --to HASH   rewrite the hash in every Keel reference, print the diff

Exit 0 on success, 1 when a check fails or no Keel reference exists, 2 on bad input or an
unwritable target.

The scan is line based and reads plain text only, not what a YAML parser would decode (such as the
escapes of a double-quoted string). A line that starts with `uses:` or `- uses:` and names a Keel
workflow once is a reference. Any other line, comments aside, that names `<keel-repo>/.github/workflows/`
(a flow mapping, a quoted key, a value on the next line, an anchor, a second mention on the same line,
a `name:` or `run:` value) is refused: `check` fails on it and `move` exits 2 and writes nothing.
`move` changes only the characters after the `@` of the references, replaces each changed file by
renaming a temporary file over it, and writes only regular files directly under .github/workflows/.
"""

import argparse
import difflib
import os
import re
import stat
import sys
import tempfile
from pathlib import Path

DEFAULT_KEEL_REPO = "quiet-node/keel"
FULL_HASH = re.compile(rb"[0-9a-f]{40}")
NEW_HASH = re.compile(r"[0-9a-f]{40}")
REPO_NAME = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")
NO_REFERENCE = "no Keel workflow reference found"
NOT_A_USES_LINE = "Keel workflow reference is not a plain 'uses: <repo>/.github/workflows/<name>.yml@<hash>' line"


class PinError(Exception):
    """A problem with the project or its files that stops the run with exit code 2."""


def uses_pattern(keel_repo):
    """Return the compiled pattern of a plain `uses:` line that calls a workflow of keel_repo.

    GitHub reads owner and repository names without regard to case, so the repository part is
    matched the same way; otherwise `Quiet-Node/Keel/...@main` would slip past the check. A line
    is plain only when the Keel path appears on it once: a second mention after the reference
    (`uses: <pinned> }, c: { uses: <other>`) makes the line not match.
    """
    repo = b"(?i:" + re.escape(keel_repo.encode()) + b")/\\.github/workflows/"
    return re.compile(
        rb"(?P<head>[ \t]*(?:-[ \t]+)?uses:[ \t]*[\"']?)"
        + repo
        + rb"(?P<path>[^@\s\"']+)(?:@(?P<ref>[^\s\"']*))?"
        + rb"(?!.*(?<![\w.-])"
        + repo
        + rb")"
    )


def mention_pattern(keel_repo):
    """Return the pattern of any text that names a workflow of keel_repo, whatever the YAML spelling."""
    return re.compile(rb"(?<![\w.-])(?i:" + re.escape(keel_repo.encode()) + rb")/\.github/workflows/")


def unrecognized(data, pattern, mention):
    """Return the numbers of the lines of data that name a Keel workflow but are not a `uses:` reference.

    Whole-line comments are skipped.
    """
    numbers = []
    for number, line in enumerate(data.splitlines(), start=1):
        if line.lstrip().startswith(b"#") or pattern.match(line) or not mention.search(line):
            continue
        numbers.append(number)
    return numbers


def workflow_files(project, refuse_links):
    """Return the *.yml and *.yaml files directly under the project's .github/workflows/.

    With refuse_links, a symbolic link anywhere on that path raises PinError, so a rewrite can
    never reach a file outside the workflows directory.
    """
    directory = project / ".github" / "workflows"
    if refuse_links:
        for link in (project / ".github", directory):
            if link.is_symlink():
                raise PinError(f"{link.relative_to(project).as_posix()} is a symbolic link; refusing to write")
    try:
        entries = sorted(os.scandir(directory), key=lambda entry: entry.name)
    except (FileNotFoundError, NotADirectoryError):
        return []
    except OSError as error:
        raise PinError(f"{relative(project, directory)}: {error.strerror}") from error
    files = []
    for entry in entries:
        if not entry.name.endswith((".yml", ".yaml")):
            continue
        if entry.is_symlink():
            if refuse_links:
                raise PinError(f"{relative(project, entry.path)} is a symbolic link; refusing to write")
            files.append(Path(entry.path))
        elif entry.is_file(follow_symlinks=False):
            files.append(Path(entry.path))
    return files


def relative(project, path):
    """Return path relative to project, with forward slashes."""
    return Path(os.path.relpath(path, project)).as_posix()


def read(project, path):
    """Return the bytes of path; raise PinError naming the file when it cannot be read."""
    try:
        return path.read_bytes()
    except OSError as error:
        raise PinError(f"{relative(project, path)}: {error.strerror}") from error


def references(data, pattern):
    """Return (line number, match) for every Keel `uses:` line in data, a file's bytes."""
    found = []
    for number, line in enumerate(data.splitlines(keepends=True), start=1):
        match = pattern.match(line)
        if match:
            found.append((number, match))
    return found


def rewrite(data, pattern, new_hash):
    """Return data with the ref of every Keel `uses:` line replaced by new_hash.

    A line that names a workflow with no `@ref` gets `@new_hash` appended after the workflow name.
    No other byte changes.
    """
    lines = data.splitlines(keepends=True)
    for number, match in references(data, pattern):
        line = lines[number - 1]
        start, end = match.span("ref") if match.group("ref") is not None else (match.end("path"),) * 2
        prefix = b"" if match.group("ref") is not None else b"@"
        lines[number - 1] = line[:start] + prefix + new_hash + line[end:]
    return b"".join(lines)


def check(project, keel_repo):
    """Return (the one pinned hash or None, problems) for the Keel references of project."""
    pattern, mention = uses_pattern(keel_repo), mention_pattern(keel_repo)
    found, problems = [], []
    for path in workflow_files(project, refuse_links=False):
        name = relative(project, path)
        data = read(project, path)
        found.extend((name, number, match.group("ref")) for number, match in references(data, pattern))
        problems.extend(f"{name}:{number}: {NOT_A_USES_LINE}" for number in unrecognized(data, pattern, mention))
    if not found and not problems:
        return None, [NO_REFERENCE]
    hashes = set()
    for name, number, ref in found:
        if ref is not None and FULL_HASH.fullmatch(ref):
            hashes.add(ref.decode())
            continue
        shown = "" if ref is None else "@" + ref.decode(errors="replace")
        problems.append(f"{name}:{number}: Keel workflow must be pinned by a 40-character commit hash, found '{shown}'")
    if len(hashes) > 1:
        problems.append("Keel workflows are pinned to different commits: " + ", ".join(sorted(hashes)))
    return (sorted(hashes)[0] if hashes and not problems else None), problems


def diff_of(name, old, new):
    """Return the unified diff of one file as bytes."""
    out = []
    path = name.encode()
    for line in difflib.diff_bytes(
        difflib.unified_diff,
        old.splitlines(keepends=True),
        new.splitlines(keepends=True),
        fromfile=b"a/" + path,
        tofile=b"b/" + path,
    ):
        out.append(line if line.endswith(b"\n") else line + b"\n\\ No newline at end of file\n")
    return b"".join(out)


def replace_file(path, data):
    """Replace the regular file at path with data by renaming a temporary file over it.

    The temporary file sits in the same directory and takes the old file's mode, so the rename is
    atomic, a symbolic link is replaced and never followed, and a hard link to the old file keeps
    the old content.
    """
    mode = stat.S_IMODE(path.stat().st_mode)
    descriptor, temporary = tempfile.mkstemp(dir=path.parent, prefix=".keel-pin-")
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temporary, mode)
        os.replace(temporary, path)
    except BaseException:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
        raise


def move(project, keel_repo, new_hash):
    """Rewrite the pin in project to new_hash; return the unified diff bytes, or None with no reference.

    Every file is read and checked before the first one is written, so a refusal writes nothing.
    A line that names a Keel workflow but is not a plain `uses:` reference is a refusal.
    """
    pattern, mention = uses_pattern(keel_repo), mention_pattern(keel_repo)
    files = workflow_files(project, refuse_links=True)
    seen = False
    changes, refused = [], []
    for path in files:
        old = read(project, path)
        name = relative(project, path)
        refused.extend(f"{name}:{number}: {NOT_A_USES_LINE}" for number in unrecognized(old, pattern, mention))
        if references(old, pattern):
            seen = True
        new = rewrite(old, pattern, new_hash.encode())
        if new != old:
            changes.append((path, old, new))
    if refused:
        raise PinError("\n".join(refused))
    if not seen:
        return None
    for path, _, _ in changes:
        if not os.access(path, os.W_OK):
            raise PinError(f"{relative(project, path)}: not writable")
    diff = []
    for path, old, new in changes:
        try:
            replace_file(path, new)
        except OSError as error:
            raise PinError(f"{relative(project, path)}: {error.strerror}") from error
        diff.append(diff_of(relative(project, path), old, new))
    return b"".join(diff)


def keel_repo_argument(text):
    """Argparse type: an `owner/name` repository."""
    if not REPO_NAME.fullmatch(text):
        raise argparse.ArgumentTypeError(f"'{text}' is not owner/name")
    return text


def build_parser():
    """Return the argument parser of the two subcommands."""
    parser = argparse.ArgumentParser(description="Check or move the hash Keel's workflows are pinned to.")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("project_dir", type=Path, help="the project's root directory")
    common.add_argument(
        "--keel-repo",
        type=keel_repo_argument,
        default=DEFAULT_KEEL_REPO,
        help=f"repository whose workflows are Keel's (default {DEFAULT_KEEL_REPO})",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("check", parents=[common], help="fail unless every Keel reference has one full hash")
    mover = commands.add_parser("move", parents=[common], help="rewrite the hash in every Keel reference")
    mover.add_argument("--to", required=True, help="the new 40-character lowercase commit hash")
    return parser


def main(argv=None):
    """Run the command; return the process exit code."""
    args = build_parser().parse_args(argv)
    if not args.project_dir.is_dir():
        print(f"{args.project_dir}: not a directory", file=sys.stderr)
        return 2
    try:
        if args.command == "check":
            pinned, problems = check(args.project_dir, args.keel_repo)
            for problem in problems:
                print(problem, file=sys.stderr)
            if problems:
                return 1
            print(f"Keel workflows are pinned to {pinned}")
            return 0
        if not NEW_HASH.fullmatch(args.to):
            print(f"--to must be 40 lowercase hex characters, found '{args.to}'", file=sys.stderr)
            return 2
        diff = move(args.project_dir, args.keel_repo, args.to)
        if diff is None:
            print(NO_REFERENCE, file=sys.stderr)
            return 1
        sys.stdout.flush()
        sys.stdout.buffer.write(diff)
        sys.stdout.buffer.flush()
        return 0
    except PinError as error:
        print(error, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
