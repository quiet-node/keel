---
name: commit
description: Commit the staged change under a Conventional Commits title built from the ticket type, checked by scripts/check_commit_title.py, signed off, title only. Use when committing in a repository that adopted Keel.
---

# /keel:commit

Commit the staged change. The commit is a title and a sign-off trailer, nothing else.

## Steps

1. Read the branch name with `git branch --show-current`. It has the form `<type>/<n>-<slug>`. Take the ticket number `<n>` and the branch prefix `<type>` from it. If the name does not match, stop and say so.
2. Read the ticket type: `gh issue view <n> --json body`. The type is the line under the `## Type` heading.
3. Map the ticket type to a commit type through `tickets.types` in `.claude/keel.toml`. If the ticket type is not a key there, stop and say so.
4. If the branch prefix and the mapped commit type differ, stop with a message naming both. Do not commit.
5. Draft the title as `<type>: <description>`. The description says what the change does, in the imperative, in one line. Write no backtick, `$`, double quote or backslash in it: the shell would change the title between the check and the commit. Add `(<scope>)` only when `commits.scopes` lists scopes. Add `!` before the colon only for a breaking change.
6. Check it: `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/check_commit_title.py" --title "<title>"`. On exit 1, fix the title from the printed errors and check again. On exit 2, stop and report the config error.
7. Commit: `git commit -s -m "<title>"`. Use exactly one `-m`. The commit then holds the title and one `Signed-off-by:` line.

## Never

- Never write a body. No second `-m`, no `Co-Authored-By:` line.
- Never push.
- Never amend, rebase, or rewrite history: a mistake becomes a new commit.
- Never pass `--no-verify`.
