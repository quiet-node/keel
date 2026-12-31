---
name: commit
description: Commit the staged change under a Conventional Commits title built from the ticket type, checked by shared/check_commit_title.py, signed off, title only. Use when committing in a repository that adopted Keel.
---

# /keel:commit

Commit the staged change. The commit is a title and a sign-off trailer, nothing else.

## Steps

1. Read the branch name with `git branch --show-current`. Read the config from the pull request's base branch, as CI does: the base is `gh pr view --json baseRefName --jq .baseRefName`, or, when no pull request exists for the branch, the default branch, `gh repo view --json defaultBranchRef --jq .defaultBranchRef.name`. Call it `<base>` and run `git fetch origin <base>`. Make a fresh folder `<cfg>` with `mktemp -d`, then save the config there: `mkdir <cfg>/.claude && git show origin/<base>:.claude/keel.toml > <cfg>/.claude/keel.toml`. If its `branches.grandfathered` list holds the branch name, the branch keeps its old name: skip to step 4, with `<type>` the commit type that fits the change. Otherwise the branch has the form `<type>/<n>-<slug>`. Take the ticket number `<n>` and the branch prefix `<type>` from it. If the name does not match, stop and say so.
2. Read the ticket type. Save the ticket, `gh issue view <n> --json body,labels > <cfg>/ticket.json`, and run `python3 "${CLAUDE_PLUGIN_ROOT}/skills/pr-check/check_pr.py" --ticket-type --ticket-file <cfg>/ticket.json`. It prints the type: the ticket's `type:` label, or, for a ticket with no such label, the type its `## Type` section names. On exit 1, stop and show its message.
3. If the ticket type and the branch prefix differ, ignoring letter case, stop with a message naming both. Do not commit.
4. Draft the title as `<type>: <description>`, where `<type>` is the branch prefix, or on a grandfathered branch the type step 1 chose. The description says what the change does, in the imperative, in one line with no tab or other control character. Write no backtick, `$`, double quote or backslash in it: the shell would change the title between the check and the commit. Add `(<scope>)` only when `commits.scopes` lists scopes. Add `!` before the colon only for a breaking change.
5. Check it against the scopes of that base config: `python3 "${CLAUDE_PLUGIN_ROOT}/shared/check_commit_title.py" --project-dir <cfg> --title "<title>"`. On exit 1, fix the title from the printed errors and check again. On exit 2, stop and report the config error.
6. Commit: `git commit -s -m "<title>"`. Use exactly one `-m`. The commit then holds the title and one `Signed-off-by:` line.

## Never

- Never write a body. No second `-m`, no `Co-Authored-By:` line.
- Never push.
- Never amend, rebase, or rewrite history: a mistake becomes a new commit.
- Never pass `--no-verify`.
