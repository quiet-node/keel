#!/usr/bin/env python3
"""Check and move the commit hash a project pins Keel's reusable workflows to.

A project calls Keel with `uses: <keel-repo>/.github/workflows/<name>.yml@<hash>` in its own
.github/workflows/*.yml and *.yaml files. Only a full 40-character lowercase commit hash is allowed
after the `@`, so Keel cannot change what judges the project's pull requests without a pull request
in the project.

  pin.py check <project-dir>            every Keel reference carries one and the same full hash
  pin.py move <project-dir> --to HASH   rewrite the hash in every Keel reference, print the diff

Exit 0 on success, 1 when a check fails or no Keel reference exists, 2 on bad input or an
unwritable target. The scan is line based: it reads lines that start with `uses:` or `- uses:`.
`move` changes only the characters after the `@` of those lines, writes only regular files
directly under .github/workflows/, and leaves everything else to the caller.
"""

import argparse
import difflib
import os
import re
import sys
from pathlib import Path

DEFAULT_KEEL_REPO = "quiet-node/keel"
FULL_HASH = re.compile(rb"[0-9a-f]{40}")
REPO_NAME = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")
NO_REFERENCE = "no Keel workflow reference found"
NO_FOLLOW = getattr(os, "O_NOFOLLOW", 0)


class PinError(Exception):
    """A problem with the project or its files that stops the run with exit code 2."""


def uses_pattern(keel_repo):
    """Return the compiled pattern of a `uses:` line that calls a workflow of keel_repo.

    GitHub reads owner and repository names without regard to case, so the repository part is
    matched the same way; otherwise `Quiet-Node/Keel/...@main` would slip past the check.
    """
    return re.compile(
        rb"(?P<head>[ \t]*(?:-[ \t]+)?uses:[ \t]*[\"']?)"
        + b"(?i:"
        + re.escape(keel_repo.encode())
        + b")/\\.github/workflows/(?P<path>[^@\\s\"']+)(?:@(?P<ref>[^\\s\"']*))?"
    )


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
    """Return (exit code, problems) for the Keel references of project."""
    pattern = uses_pattern(keel_repo)
    found = []
    for path in workflow_files(project, refuse_links=False):
        name = relative(project, path)
        found.extend((name, number, match.group("ref")) for number, match in references(read(project, path), pattern))
    if not found:
        return None, [NO_REFERENCE]
    problems, hashes = [], set()
    for name, number, ref in found:
        if ref is not None and FULL_HASH.fullmatch(ref):
            hashes.add(ref.decode())
            continue
        shown = "" if ref is None else "@" + ref.decode(errors="replace")
        problems.append(f"{name}:{number}: Keel workflow must be pinned by a 40-character commit hash, found '{shown}'")
    if len(hashes) > 1:
        problems.append("Keel workflows are pinned to different commits: " + ", ".join(sorted(hashes)))
    return (sorted(hashes)[0] if not problems else None), problems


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


def write_in_place(path, data):
    """Overwrite the regular file at path, refusing to follow a symbolic link."""
    descriptor = os.open(path, os.O_WRONLY | os.O_TRUNC | NO_FOLLOW)
    with os.fdopen(descriptor, "wb") as handle:
        handle.write(data)


def move(project, keel_repo, new_hash):
    """Rewrite the pin in project to new_hash; return the unified diff bytes, or None with no reference.

    Every file is read and checked before the first one is written, so a refusal writes nothing.
    """
    pattern = uses_pattern(keel_repo)
    files = workflow_files(project, refuse_links=True)
    seen = False
    changes = []
    for path in files:
        old = read(project, path)
        if references(old, pattern):
            seen = True
        new = rewrite(old, pattern, new_hash.encode())
        if new != old:
            changes.append((path, old, new))
    if not seen:
        return None
    for path, _, _ in changes:
        if not os.access(path, os.W_OK):
            raise PinError(f"{relative(project, path)}: not writable")
    diff = []
    for path, old, new in changes:
        try:
            write_in_place(path, new)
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
        if not FULL_HASH.fullmatch(args.to.encode()):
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
